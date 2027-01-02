from __future__ import annotations

import json
import logging
import os
import re
import sys
import time
from contextlib import ExitStack
from dataclasses import dataclass
from typing import Optional

from agents_service import AgentManager, parse_model_ref
from core.app.app_manager import AppTabManager
from core.app.context_render import cache_cuts
from core.agent.command_input import (
    agent_identity_line,
    app_not_found_error,
    apps_observation,
    array_element_error,
    clamp_max_past_actions,
    close_result,
    hide_result,
    command_result,
    coerce_tab_label,
    context_observation,
    coerce_app_id,
    coerce_time_value,
    error_result,
    help_catalog,
    help_observation,
    hidden_context_tabs,
    input_command_payload,
    input_past_action,
    is_positive_duration,
    is_paused,
    normalize_alarm_time,
    normalize_command,
    normalize_item,
    normalize_time_type,
    note_result,
    clamp_note_lifetime,
    parse_note_lifetime,
    open_result,
    parse_json_block as _parse_json_block_shared,
    past_actions_error,
    paused_error,
    RECOGNIZED_COMMANDS,
    resolve_context_window,
    service_unavailable_error,
    strip_reserved_action_keys,
    tabs_observation,
    target_from_raw,
    truncate_note_title,
    unescape_input_quotes,
    unknown_command_error,
    wait_duration_outcome,
    wait_until_outcome,
)
from core.agent.toggle_guard import (
    HINT_AT_REVERSALS,
    STALL_AT_REVERSALS,
    TOGGLE_HINT_TEXT,
    TabToggleGuard,
)
from core.past_action.past_actions import PastActionsService
from core.time.alarm_service import (
    collect_alarm_notification_with_ids,
    normalize_alarm_message,
    render_alarm_notification,
)
from endpoint import EndpointManager, Message
from apps_service import AgentAppManager

logger = logging.getLogger(__name__)

# Tool-call dialects a model emits when it ignores the JSON command protocol
# (XML wrappers, DSML markers, function-call tags). A turn whose reply matches
# but dispatched no command produced nothing executable, so the loop feeds one
# bounded corrective row back instead of silently declaring the goal finished.
_UNEXECUTED_TOOL_CALL_RE = re.compile(
    r"</?(?:tool_call|tool_calls|invoke|execute|function|parameter)\b"
    r"|<function=|<\|DSML\|"
    # Q03 2026-12-20: the model also emitted a bare XML app call
    # (<read_from_file app_id="..."><path>...</path></read_from_file>) as its
    # final answer; the run was declared completed instead of repaired.
    r"|<[a-z_][a-z0-9_]*\s+app_id="
    # Q05 2026-12-23: the same dialect without app_id= - <open_app id="..."/>,
    # <list_directory path="..."/> - was not repaired either. The command
    # vocabulary below is the harness's own, so prose/HTML answers stay clear.
    r"|<(?:open_app|get_app_schema|close_tab|read_from_file|write_to_file"
    r"|list_directory|edit_file|file_search|code_grep)\b",
    re.IGNORECASE,
)

# Per-turn command batch guard (Q38/Q40 2026-12-29): runaway reasoning turns
# emitted JSON arrays with 468-578 duplicate execute calls in one turn,
# spiking subsequent turn inputs by +27k-68k tokens. Keep both ceilings high
# enough for legitimate multi-file batches while stopping runaway loops.
MAX_COMMANDS_PER_TURN = 32
MAX_IDENTICAL_COMMANDS_PER_TURN = 2

_PROTOCOL_REPAIR_HINT = (
    'Invalid tool-call format. Use JSON instead: '
    '{"command":"open_app","app_id":"<id>"}'
)

# Research E16e: repair-hint content A/B. "generic" (default) is the constant
# above byte for byte; "concrete" quotes the model's own unexecuted blob back
# (bounded) with a one-line corrected JSON example, to separate "the cap is not
# the mechanism" from "the hint text is not either".
_PROTOCOL_REPAIR_HINT_CONCRETE = (
    "Invalid tool-call format - that reply was not an executable JSON command. "
    "You wrote: {blob}\n"
    "Reply with plain JSON commands only, one per line, e.g. "
    '{"command":"execute","app_id":"edit_file","params":'
    '{"filePath":"<path>","oldString":"...","newString":"..."}}'
)

# Research E11c: pre-stall nudge for the exact-repeat guard (opt-in per server
# process via COGNITHOR_EXACT_REPEAT_HINT=1) and the env knobs themselves.
_EXACT_REPEAT_HINT_TEXT = (
    "Same commands repeated with no progress: change your approach, or if "
    "the goal is done, report and stop"
)

# Research E17: the T-2 wrap-up hint is the only close-out nudge the loop gives.
# A/B its wording per server process via COGNITHOR_WRAP_UP_HINT: "generic"
# (default, the old constant byte for byte) vs "explicit" - same length class,
# but it tells the model to stop reading and write the deliverable.
_WRAP_UP_HINT_GENERIC = (
    "2 turns left: if the goal is done, reply with the final answer now"
)
_WRAP_UP_HINT_EXPLICIT = (
    "2 turns left: stop reading; write the deliverable and finish now"
)


def _wrap_up_hint_text(turns_left: int = 2) -> str:
    """Close-out hint wording (E17 A/B; unset = the old T-2 text exactly).

    E17b moves the hint earlier; the leading count is swapped for the real
    number of turns left so the hint never lies about the remaining budget
    (at 2 turns the default text is byte-identical to the old constant).
    """
    choice = os.environ.get("COGNITHOR_WRAP_UP_HINT", "generic")
    if str(choice).strip().lower() == "explicit":
        text = _WRAP_UP_HINT_EXPLICIT
    else:
        text = _WRAP_UP_HINT_GENERIC
    if turns_left != 2:
        text = text.replace("2 turns left", f"{turns_left} turns left", 1)
    return text


def _wrap_up_turns_left() -> int:
    """Turns left when the wrap-up hint fires (default 2, env for E17b)."""
    try:
        return max(1, int(os.environ.get("COGNITHOR_WRAP_UP_TURNS_LEFT", "2")))
    except ValueError:
        return 2


def _exact_repeat_stall_turns() -> int:
    """Identical turns needed to stall (default 5, env overridable for E11c).

    E11c sweep: at 3 the guard stalled 0/5 runs of a goal that repeats an
    identical read pair on purpose and writes on turn 5/6 (5/5 pass at 5);
    at 5 a true no-progress loop costs at most two more turns. Kept equal to
    the soft target guard's stall threshold.
    """
    try:
        return max(2, int(os.environ.get("COGNITHOR_EXACT_REPEAT_STALL", "5")))
    except ValueError:
        return 5


def _exact_repeat_hint_enabled() -> bool:
    """Whether the exact-repeat guard emits one hint before it stalls."""
    return os.environ.get("COGNITHOR_EXACT_REPEAT_HINT", "0") == "1"


def _target_repeat_hint_at() -> int:
    """Same-target repeats that trigger the soft hint (default 3 -> 4 turns).

    E4g2 sweep: by default the hint fires two turns before the target stall
    (at streak 4 of 6); an earlier hint tests whether a sooner nudge stops a
    refinement loop without losing its writes. Clamped to 1..4 so the stall
    at target_repeat 5 stays the terminal bound. Unset env = old behaviour.
    """
    try:
        return min(4, max(1, int(os.environ.get("COGNITHOR_TARGET_REPEAT_HINT", "3"))))
    except ValueError:
        return 3


def _target_repeat_hint_once() -> bool:
    """E4g2b: fire the same-target hint at most once per goal (default off).

    The hint currently re-arms whenever the target streak breaks and rebuilds,
    so an early threshold can nudge a run several times. The one-shot arm keeps
    the first nudge only; unset reproduces today's behaviour exactly.
    """
    return os.environ.get("COGNITHOR_TARGET_REPEAT_HINT_ONCE", "0") == "1"


def _max_protocol_repairs() -> int:
    """Corrective retries after an unexecuted tool-call dialect (default 2).

    Research E16d: the DSML-ending runs in E5 exhaust this cap and are then
    declared ``completed``; the knob is env overridable per server process so
    the sweep can test whether more repairs convert the blob into an executed
    call. Unset env reproduces the old constant exactly.
    """
    try:
        return max(0, int(os.environ.get("COGNITHOR_MAX_PROTOCOL_REPAIRS", "2")))
    except ValueError:
        return 2


def _protocol_repair_hint(blob: str = "") -> str:
    """Repair-hint text (E16e A/B; unset = the old constant exactly).

    ``COGNITHOR_REPAIR_HINT=concrete`` quotes the model's own unexecuted blob
    back, bounded (400 chars, whitespace collapsed), plus a one-line corrected
    JSON example. Any other value keeps the generic hint.
    """
    choice = os.environ.get("COGNITHOR_REPAIR_HINT", "generic")
    if str(choice).strip().lower() != "concrete":
        return _PROTOCOL_REPAIR_HINT
    text = " ".join((blob or "").split())[:400]
    return _PROTOCOL_REPAIR_HINT_CONCRETE.replace("{blob}", text or "<empty reply>")


def _looks_like_unexecuted_tool_call(text: str) -> bool:
    # DSML markers arrive with ASCII bars or the fullwidth bar (U+FF5C) the
    # model actually emits; normalize the fullwidth form onto the canonical
    # dialect before matching so the repair hint fires for both.
    if not text:
        return False
    return bool(_UNEXECUTED_TOOL_CALL_RE.search(text.replace("\uff5c", "|")))


_EVENT_PARAM_MAX_STR = 300
_EVENT_PARAM_MAX_ITEMS = 50
_EVENT_PARAM_MAX_DEPTH = 8


def _bounded_params_for_event(value, depth: int = 0):
    """Small JSON-safe copy of a failed command's model-supplied params.

    The live run-event lane must stay bounded, but the *shape* of a failed
    execute is exactly what a later diagnosis needs: which key the model put
    the path under (``action`` / ``params`` / flat beside ``app_id``) and its
    value (E4c: several shapes silently dispatch as an empty path). Long
    payloads (file contents) are elided; the event log's own redaction still
    masks secrets and non-JSON values afterwards.
    """
    if depth > _EVENT_PARAM_MAX_DEPTH:
        return "[depth limit]"
    if isinstance(value, dict):
        items = list(value.items())[:_EVENT_PARAM_MAX_ITEMS]
        out = {str(key): _bounded_params_for_event(item, depth + 1)
               for key, item in items}
        if len(value) > _EVENT_PARAM_MAX_ITEMS:
            out["_truncated_keys"] = len(value) - _EVENT_PARAM_MAX_ITEMS
        return out
    if isinstance(value, (list, tuple)):
        out = [_bounded_params_for_event(item, depth + 1)
               for item in list(value)[:_EVENT_PARAM_MAX_ITEMS]]
        if len(value) > _EVENT_PARAM_MAX_ITEMS:
            out.append(f"... ({len(value) - _EVENT_PARAM_MAX_ITEMS} more)")
        return out
    if isinstance(value, str) and len(value) > _EVENT_PARAM_MAX_STR:
        return value[:_EVENT_PARAM_MAX_STR] + f"... ({len(value)} chars)"
    return value


def _result_is_failure(data) -> bool:
    """Whether a command result is a failure, for the run-event lane.

    Presence of an ``error`` key is not failure: several handlers keep the
    key on success with an empty string (agent_mail, plan_rehearsal,
    plan_validate, edit_plan, launch_decision). A real error value, or an
    explicit ``success: false``, is.
    """
    return isinstance(data, dict) and bool(
        data.get("error") or data.get("success") is False)


def _stored_max_pa(agent) -> int:
    """Resolve a stored max_past_actions exactly like the simulator (issue #460).

    Explicit-None only (mirrors the #205 context_window fix): a legacy falsy
    ``0`` stays ``0`` so the shared clamp maps it to 3 on both paths, instead
    of ``or 15`` substituting 15 in the runner while the simulator clamps to 3.
    ``clamp_max_past_actions`` maps None/unparseable to its default (15).
    """
    stored = getattr(agent, "max_past_actions", None)
    return clamp_max_past_actions(None if stored is None else stored)


@dataclass(frozen=True)
class _CommandEffect:
    """Tell the scanner how to remove the block and carry its result forward."""

    drop_block: bool = False
    injected: str | None = None
    wait_seconds: float | None = None


_DROP_COMMAND = _CommandEffect(drop_block=True)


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
        # Issue #355: live run-event lane. The API worker sets event_sink (a
        # ``(run_id, event_type, data)`` callable) and event_run_id before a
        # run; simulator/offline use leaves both None and stays silent.
        self.event_sink = None
        self.event_run_id = None
        # Issue #085: set by _handle_commands_in_order when a response command
        # actually changed visible state, so run() can skip a redundant
        # post-command context rebuild on a pure no-op response.
        self._last_commands_mutated = False

    def emit_event(self, event_type: str, data: Optional[dict] = None) -> None:
        """Append one live run event, best-effort (issue #355).

        Never raises: observation must not break the turn. Only the buffered,
        provider-exposed facts are emitted — no chain-of-thought is fabricated.
        """
        sink = getattr(self, "event_sink", None)
        run_id = getattr(self, "event_run_id", None)
        if sink is None or run_id is None:
            return
        try:
            sink(run_id, event_type, data or {})
        except Exception:
            logger.exception("Failed to emit %s for run %s", event_type, run_id)

    def _turn_connection_scope(self):
        """Enter a turn-scoped DB connection shared by this turn's delegates."""
        for holder in (self.app_tab_mgr, self.agent_mgr, self.past_actions_svc,
                       self.alarm_svc, self.time_svc, self.diary_svc,
                       self.agent_app_mgr, self.notes_manager):
            svc = getattr(holder, "_svc", None)
            if svc is not None and not getattr(svc, "degraded", False):
                return svc.request_connection()
        return None

    def _build_agent_context(self, agent_id: str, agent, max_pa: int) -> str:
        """Rebuild the tab-world context with one canonical flag set.

        Both the pre-LLM snapshot (issue #082) and the post-command refresh
        (issue #085) go through here so the two saved snapshots cannot drift
        in shape. Alarm-notification decoration is deliberately NOT added
        here — it belongs to the LLM prompt path only (#085 point 2).
        """
        return self.app_tab_mgr.get_agent_context(
            agent_id,
            max_past_actions=max_pa,
            show_context_window=agent.show_context_window,
            # Issue #205: an explicit 0 is a real cap, not a missing value.
            # The simulator's `getattr(agent, "context_window", 4096)` keeps 0,
            # so `or` here used to write 4096 into __context_window__ on this
            # path while the rehearsal wrote 0. Resolve on explicit None only.
            # Issue #361: that resolution now lives in one shared helper used by
            # the simulator too, so a NULL cap cannot abort the rehearsal.
            context_window=resolve_context_window(agent.context_window),
            agent_can_change_max_past_actions=agent.agent_can_change_max_past_actions,
            show_notes=getattr(agent, "show_notes", True),
            show_diary=getattr(agent, "show_diary", True),
            show_time=getattr(agent, "show_time", True),
            notes_manager=self.notes_manager,
        )

    def run(
        self,
        agent_id: str,
        system_prompt: str = "",
        temperature: float = 0.7,
        max_tokens: Optional[int] = None,
    ) -> dict:
        t0 = time.perf_counter()
        # Issue #083: a turn that raises (chat failure, command/past-action
        # handling error) used to leave no agent_runs row at all. Track the
        # evidence in locals so the `finally` below can always write telemetry
        # — status="failed" with whatever is known — and still re-raise the
        # original exception unchanged. Tracking stays best-effort so the
        # observability write never masks the primary failure.
        status = "failed"
        error: Optional[str] = None
        agent = None
        ctx: Optional[str] = None
        saved_final = False
        provider = None
        model = None
        usage = None
        wait_seconds: Optional[float] = None
        t_chat_start: Optional[float] = None
        t_chat_end: Optional[float] = None
        t_handle_start: Optional[float] = None
        t_handle_end: Optional[float] = None
        # Issue #554: one scoped connection per turn — every service delegate
        # in this turn shares it instead of opening/closing per call.
        # Per-call commit/rollback semantics are preserved by savepoints in
        # SecureDbService.connection, and the scope only ever reuses the
        # connection of the same service instance (no #461 cross-DB leak).
        turn_connections = ExitStack()
        try:
            turn_scope = self._turn_connection_scope()
            if turn_scope is not None:
                turn_connections.enter_context(turn_scope)
            agent = self.agent_mgr.get_agent(agent_id)
            if agent is None:
                raise ValueError(f"Agent not found: {agent_id}")
            if is_paused(agent):
                raise ValueError(paused_error(agent_id))

            # Issue #076: only *freshly* triggered alarms get the full ringing
            # banner. Previously-triggered-but-unacknowledged alarms used to be
            # re-prepended on EVERY turn (fresh + previous, deduped), spamming the
            # rebuilt context with the same multi-line block. Keep them discoverable
            # with a single bounded reminder line instead, and leave acknowledgement
            # / persistence semantics untouched. #116: the banner builder is shared
            # with the simulator so the two context paths cannot drift.
            # Issue #248: keep the fresh ids so the end-of-turn rebuild below
            # re-renders from current DB state instead of re-prepending a stale
            # banner for an alarm acknowledged mid-turn.
            alarm_notification, alarm_fresh_ids = collect_alarm_notification_with_ids(
                self.alarm_svc, agent_id)

            max_pa = _stored_max_pa(agent)
            self.app_tab_mgr.advance_turn(agent_id, notes_manager=self.notes_manager,
                                          show_notes=getattr(agent, "show_notes", True))
            ctx = self._build_agent_context(agent_id, agent, max_pa)
            # Issue #082: persist the *delivered* turn context, not the pre-alarm
            # snapshot. The [Alarm Ringing!] banner is prepended below before the
            # prompt is built, so save it in the same single source of truth the
            # model receives — otherwise inspected/stored context omits the alarm
            # state the agent actually saw on this turn.
            if alarm_notification:
                ctx = alarm_notification + "\n\n" + ctx if ctx else alarm_notification

            # Issue #329: the post-command snapshot below overwrites this
            # pre-LLM write on every successful production turn, so emit it
            # only when no post-command save will run (runner without
            # past_actions_svc and no mutation). Failures are recorded once
            # in the except path instead.
            if self.agent_mgr and self.past_actions_svc is None:
                self.agent_mgr.save_agent_context(agent_id, ctx)

            # Issue #103: context_window / max_past_actions /
            # agent_can_change_max_past_actions are already rendered every turn
            # by the persistent __context_window__ and __past_actions__ tabs, so
            # re-serializing them here as an indented JSON banner paid for the
            # same tokens twice. Keep only the identity unique to this banner
            # and emit it as one compact line.
            # Issue #421: one bounded identity line, shared with the
            # simulator's context panels so the human sees what the model saw.
            agent_info = agent_identity_line(agent.name, agent.agent_id)

            context_text = agent_info + ("\n\n" + ctx if ctx else "")

            if system_prompt:
                content = system_prompt + "\n\n" + context_text
            else:
                content = context_text

            messages = [Message(role="user", content=content, cache_cuts=cache_cuts(content))]

            if agent.model_ref:
                try:
                    provider, model = parse_model_ref(agent.model_ref)
                except Exception:
                    logger.error("Failed to parse model_ref '%s', falling back to default provider", agent.model_ref, exc_info=True)

            t_chat_start = time.perf_counter()
            # Issue #355: live lane — the buffered provider call is the only
            # inference fact we can honestly observe (no fabricated deltas).
            self.emit_event("inference_started",
                            {"provider": provider, "model": model})
            # Issue #343: the stored backup_model_ref was advisory-only — a
            # primary-provider failure aborted the turn even though a fallback
            # exists. Retry once against the backup reference; the run stats
            # and returned usage record which provider/model actually served
            # the turn. Both-provider failure still fails the turn (#083).
            fallback_used = False
            delta_kind: Optional[str] = None
            delta_buf: list[str] = []
            delta_last_flush = time.monotonic()

            def _flush_delta() -> None:
                nonlocal delta_kind, delta_last_flush
                if not delta_buf or delta_kind is None:
                    return
                text = "".join(delta_buf)
                delta_buf.clear()
                ev_type = "reasoning_delta" if delta_kind == "reasoning" else "content_delta"
                self.emit_event(ev_type, {"text": text})
                delta_last_flush = time.monotonic()

            def _on_delta(kind: str, text: str) -> None:
                nonlocal delta_kind
                if not text:
                    return
                if delta_kind is not None and kind != delta_kind:
                    _flush_delta()
                delta_kind = kind
                delta_buf.append(text)
                if sum(len(s) for s in delta_buf) >= 80 or (time.monotonic() - delta_last_flush) >= 0.12:
                    _flush_delta()

            stream_cb = _on_delta if self.event_sink is not None else None
            try:
                if stream_cb is not None:
                    response, usage = self.endpoint_mgr.chat(
                        messages=messages,
                        provider=provider,
                        model=model,
                        temperature=temperature,
                        max_tokens=max_tokens,
                        context=agent_id,
                        on_delta=stream_cb,
                    )
                else:
                    response, usage = self.endpoint_mgr.chat(
                        messages=messages,
                        provider=provider,
                        model=model,
                        temperature=temperature,
                        max_tokens=max_tokens,
                        context=agent_id,
                    )
            except Exception:
                _flush_delta()
                backup_ref = getattr(agent, "backup_model_ref", None)
                if not backup_ref:
                    raise
                try:
                    backup_provider, backup_model = parse_model_ref(backup_ref)
                except Exception:
                    logger.error(
                        "Failed to parse backup_model_ref '%s'; aborting turn",
                        backup_ref, exc_info=True)
                    raise
                logger.warning(
                    "Primary provider failed for agent %s; retrying with backup '%s'",
                    agent_id, backup_ref)
                if stream_cb is not None:
                    response, usage = self.endpoint_mgr.chat(
                        messages=messages,
                        provider=backup_provider,
                        model=backup_model,
                        temperature=temperature,
                        max_tokens=max_tokens,
                        context=agent_id,
                        on_delta=stream_cb,
                    )
                else:
                    response, usage = self.endpoint_mgr.chat(
                        messages=messages,
                        provider=backup_provider,
                        model=backup_model,
                        temperature=temperature,
                        max_tokens=max_tokens,
                        context=agent_id,
                    )
                provider, model, fallback_used = backup_provider, backup_model, True
            finally:
                _flush_delta()
            t_chat_end = time.perf_counter()
            # Issue #355: buffered usage plus streamed reasoning length metadata.
            reasoning_text = getattr(usage, "reasoning_content", "") or ""
            self.emit_event("inference_finished", {
                "provider": provider,
                "model": getattr(usage, "model", model) or "",
                "input_tokens": getattr(usage, "input_tokens", 0) or 0,
                "output_tokens": getattr(usage, "output_tokens", 0) or 0,
                "reasoning_chars": len(reasoning_text),
                "reasoning_present": bool(reasoning_text),
                # Research 2026-12-18: the prompt-cache split, when reported.
                "cache_read_tokens": getattr(usage, "cache_read_tokens", 0) or 0,
                "cache_write_tokens": getattr(usage, "cache_write_tokens", 0) or 0,
                "fallback_used": fallback_used,
            })

            t_handle_start = time.perf_counter()
            response, wait_seconds, command_results, result_only = self._handle_commands_in_order(
                response, agent, agent_id)
            # Issue #355: one tool event per consumed command result.
            for entry in command_results or []:
                data = entry.get("data") if isinstance(entry, dict) else None
                event_data = {
                    "command": entry.get("command") if isinstance(entry, dict) else None,
                    "app_id": entry.get("app_id") if isinstance(entry, dict) else None,
                    "ok": not _result_is_failure(data),
                }
                # E4c: a failed execute's params are the only record of the
                # shape that was silently accepted; successful ones are
                # frequent and carry no diagnostic need, so stay quiet.
                params = entry.get("params") if isinstance(entry, dict) else None
                if params is not None:
                    event_data["params"] = params
                self.emit_event("tool_finished", event_data)

            # Issue #170: `config max_past_actions` updates the agent mid-turn,
            # but `max_pa` was captured before the LLM call. The simulator
            # refreshes its local limit inside the config branch; recompute from
            # the now-authoritative agent here so trim_actions keeps the same
            # history in both dispatch paths (a stale small cap physically
            # deletes rows the rehearsal preserves). This same value drives the
            # end-of-turn rebuilt context, so saved context and kept rows agree.
            max_pa = _stored_max_pa(agent)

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

            # Issue #085: the snapshot saved before the LLM call is stale once
            # response commands have opened tabs, executed apps, touched notes/
            # diary/alarms/config and written past actions. Refresh it once at
            # end of turn using the same canonical builder so the DB-stored
            # context reflects the world the agent actually ended in. Keep the
            # #082 alarm-decoration on the saved copy (it is what the agent saw)
            # without touching the already-sent prompt, and skip the rebuild
            # only when nothing in the turn could have mutated the context.
            # Issue #248: re-render the banner from current DB state — an
            # in-turn acknowledge_alarm deleted the row, so the pre-captured
            # string would be a stale banner for a cleared alarm.
            if (self.agent_mgr and
                    (self._last_commands_mutated or self.past_actions_svc is not None)):
                alarm_notification = render_alarm_notification(
                    self.alarm_svc, agent_id, alarm_fresh_ids)
                final_ctx = self._build_agent_context(agent_id, agent, max_pa)
                if alarm_notification:
                    final_ctx = (alarm_notification + "\n\n" + final_ctx
                                 if final_ctx else alarm_notification)
                self.agent_mgr.save_agent_context(agent_id, final_ctx)
                saved_final = True

            t_handle_end = time.perf_counter()
            status = "completed"
        except Exception as exc:
            error = f"{type(exc).__name__}: {exc}"
            # Issue #329: a failed turn never reaches the post-command save —
            # persist the delivered (pre-LLM) context once so the failure
            # stays observable, without restoring the per-turn double write.
            if self.agent_mgr is not None and ctx is not None and not saved_final:
                try:
                    self.agent_mgr.save_agent_context(agent_id, ctx)
                except Exception:
                    logger.exception("Failed to save failed-turn context for %s", agent_id)
            # Issue #355: failures are observable on the live lane too.
            self.emit_event("error", {"error": error})
            # A failed call still consumed wall-clock time: close the open
            # timers so the failed run row reports the real duration.
            now = time.perf_counter()
            if t_chat_start is not None and t_chat_end is None:
                t_chat_end = now
            if t_handle_start is not None and t_handle_end is None:
                t_handle_end = now
            raise
        finally:
            scope_error = None
            try:
                turn_connections.__exit__(*sys.exc_info())
            except Exception as exc:
                logger.exception("Failed to close turn-scoped connection for %s", agent_id)
                if status == "completed":
                    status = "failed"
                    scope_error = exc
                    error = f"{type(exc).__name__}: {exc}"
                    self.emit_event("error", {"error": error})

            import datetime as _dt
            t_end = time.perf_counter()
            now = _dt.datetime.now(_dt.timezone.utc).isoformat()
            try:
                self.endpoint_mgr.tracker.record_run(
                    agent_id=agent_id,
                    agent_name=(agent.name if agent is not None else None),
                    model=(usage.model if usage else (model or "")),
                    provider=provider,
                    input_tokens=usage.input_tokens if usage else 0,
                    output_tokens=usage.output_tokens if usage else 0,
                    cost=usage.cost if usage else 0.0,
                    total_duration_ms=(t_end - t0) * 1000,
                    llm_duration_ms=((t_chat_end - t_chat_start) * 1000
                                     if t_chat_start is not None and t_chat_end is not None else 0.0),
                    harness_duration_ms=((t_handle_end - t_handle_start) * 1000
                                         if t_handle_start is not None and t_handle_end is not None else 0.0),
                    wait_requested_ms=(wait_seconds or 0) * 1000,
                    status=status,
                    error=error,
                    started_at=now,
                    completed_at=now,
                )
            except Exception:
                logger.exception("Failed to record agent run stats for %s", agent_id)
            if scope_error is not None:
                raise scope_error

        result = {"response": response}
        if command_results:
            result["command_results"] = command_results
        if wait_seconds is not None:
            result["wait"] = wait_seconds
        # Issue #341: the turn loop needs the per-turn token/cost numbers to
        # enforce a bounded budget without reaching back into the tracker (the
        # tracker row is already written by the `finally` above). Keep this
        # additive so one-turn callers see exactly the old shape plus `usage`.
        if usage is not None:
            result["usage"] = {
                "input_tokens": getattr(usage, "input_tokens", 0) or 0,
                "output_tokens": getattr(usage, "output_tokens", 0) or 0,
                "cost": getattr(usage, "cost", 0.0) or 0.0,
                "model": getattr(usage, "model", "") or "",
                # Issue #343: which reference actually served the turn.
                "provider": provider,
                "fallback_used": fallback_used,
                # Research 2026-12-18 (E10 gap): prompt-cache split so
                # cache-inclusive cost is measurable from run reports.
                "cache_read_tokens": getattr(usage, "cache_read_tokens", 0) or 0,
                "cache_write_tokens": getattr(usage, "cache_write_tokens", 0) or 0,
            }
        return result

    def run_loop(
        self,
        agent_id: str,
        system_prompt: str = "",
        temperature: float = 0.7,
        max_tokens: Optional[int] = None,
        max_turns: int = 6,
        max_seconds: float = 120.0,
        max_total_tokens: Optional[int] = None,
        max_consecutive_failures: int = 3,
        should_cancel=None,
        run_id: Optional[str] = None,
    ) -> dict:
        """Bounded observe -> think -> act loop (issue #341).

        Each iteration is the existing one-turn ``run()`` primitive, so command
        dispatch, past-action recording, tab operations and simulator parity are
        unchanged. The *next* turn rebuilds context from the live tabs and the
        compact past actions the previous turn just recorded (never a replayed
        transcript), which is how app/tool output reaches the model.

        Stop conditions (first one wins):
          * a turn dispatches no commands -> the model produced its final answer
          * ``max_turns`` reached
          * ``max_seconds`` elapsed (checked between turns; the provider's own
            HTTP timeout bounds a single call)
          * accumulated input+output tokens exceed ``max_total_tokens``
          * ``should_cancel()`` returns True
          * ``max_consecutive_failures`` LLM/call failures in a row (the last
            exception is re-raised so callers see the real cause)

        Returns a run summary: ``status``, ``turns`` (per-turn ``run()``
        results), ``turn_count``, ``final_response``, ``usage`` and
        ``elapsed_seconds``.
        """
        started = time.monotonic()
        max_turns = max(1, int(max_turns))
        turns: list[dict] = []
        status = "max_turns"
        total_input = 0
        total_output = 0
        total_cost = 0.0
        # Research 2026-12-18 (E10 gap): prompt-cache split across turns.
        total_cache_read = 0
        total_cache_write = 0
        last_model = ""
        consecutive_failures = 0
        repair_attempts = 0
        max_repairs = _max_protocol_repairs()
        # Research E11c: the exact-repeat guard is the highest-bind knob, so the
        # threshold and an optional pre-stall hint are env-configurable per
        # server process for the sweep. Unset env = today's behaviour exactly.
        exact_stall_turns = _exact_repeat_stall_turns()
        exact_hint_enabled = _exact_repeat_hint_enabled()
        target_hint_at = _target_repeat_hint_at()
        target_hint_once = _target_repeat_hint_once()
        target_hinted = False
        exact_repeat_hinted = False
        last_signature = None
        repeat_count = 0
        last_target_key = None
        target_repeat = 0
        toggle_guard = TabToggleGuard()
        toggle_hinted = False
        wrap_up_turns_left = _wrap_up_turns_left()
        wrap_up_hinted = False
        final_response = ""
        # Observability (research E3): count every corrective hint the loop
        # emits and remember which guard ended a stalled run, so evaluators can
        # measure hint rate and stall cause per model without parsing hints out
        # of the past-actions projection.
        hint_counts = {"protocol_repair": 0, "wrap_up": 0, "repeat": 0}
        stall_reason = None
        repeat_streak = 0
        target_repeat_streak = 0
        turns_without_commands = 0
        # Issue #355: scope the live lane to this loop when a run id is given.
        previous_run_id = self.event_run_id
        if run_id is not None:
            self.event_run_id = run_id
        self.emit_event("run_started", {"max_turns": max_turns})

        while len(turns) < max_turns:
            if should_cancel is not None and should_cancel():
                status = "cancelled"
                self.emit_event("cancelled", {})
                break
            if (time.monotonic() - started) >= max_seconds:
                status = "timeout"
                break

            turn_index = len(turns) + 1
            self.emit_event("turn_started", {"turn": turn_index})
            try:
                turn = self.run(
                    agent_id,
                    system_prompt=system_prompt,
                    temperature=temperature,
                    max_tokens=max_tokens,
                )
            except Exception:
                self.emit_event("turn_ended", {"turn": turn_index, "ok": False})
                consecutive_failures += 1
                if consecutive_failures >= max(1, int(max_consecutive_failures)):
                    self.emit_event("run_ended", {"status": "failed"})
                    self.event_run_id = previous_run_id
                    raise
                logger.exception(
                    "Agent %s turn failed (%d consecutive); retrying",
                    agent_id, consecutive_failures,
                )
                continue

            consecutive_failures = 0
            turns.append(turn)
            final_response = turn.get("response", "") or ""
            self.emit_event("turn_ended", {"turn": turn_index, "ok": True,
                                          "commands": len(turn.get("command_results") or [])})

            usage = turn.get("usage") or {}
            turn_tokens = int(usage.get("input_tokens", 0) or 0) + int(
                usage.get("output_tokens", 0) or 0)
            total_input += int(usage.get("input_tokens", 0) or 0)
            total_output += int(usage.get("output_tokens", 0) or 0)
            total_cost += float(usage.get("cost", 0.0) or 0.0)
            total_cache_read += int(usage.get("cache_read_tokens", 0) or 0)
            total_cache_write += int(usage.get("cache_write_tokens", 0) or 0)
            last_model = usage.get("model", last_model) or last_model

            # Loop guard: the same command set producing the same result three
            # turns in a row is a stall (observed: a model re-reading a file it
            # already read, forever), never progress - stop instead of burning
            # the whole turn budget.
            signature = json.dumps(
                turn.get("command_results"), sort_keys=True, default=str
            )[:2000]
            if signature and signature == last_signature:
                repeat_count += 1
            else:
                repeat_count = 0
                last_signature = signature
            if (exact_hint_enabled and not exact_repeat_hinted
                    and repeat_count >= exact_stall_turns - 2):
                exact_repeat_hinted = True
                hint_counts["repeat"] += 1
                self._hint(agent_id, _EXACT_REPEAT_HINT_TEXT)
            if repeat_count >= exact_stall_turns - 1:
                repeat_streak = max(repeat_streak, repeat_count + 1)
                status = "stalled"
                stall_reason = "exact_repeat"
                break
            repeat_streak = max(repeat_streak, repeat_count + 1)
            # Soft repeat guard: the same app touching the same target on
            # consecutive turns, even with new output, is a refinement loop
            # with no stop criterion (observed: 9 rewrites of one file).
            target_key = self._turn_target_key(turn)
            if target_key and target_key == last_target_key:
                target_repeat += 1
            else:
                target_repeat = 0
                last_target_key = target_key
            target_repeat_streak = max(target_repeat_streak, target_repeat + 1)
            if (target_repeat == target_hint_at
                    and not (target_hint_once and target_hinted)):
                target_hinted = True
                hint_counts["repeat"] += 1
                self._hint_repeat(agent_id, target_repeat + 1)
            elif target_repeat >= 5:
                status = "stalled"
                stall_reason = "target_repeat"
                break
            # Oscillation guard (Q34): hide A -> unhide A -> hide A changes the
            # command and its result every turn, so neither guard above sees it.
            toggle_reversals = toggle_guard.observe(turn.get("command_results"))
            if toggle_reversals >= STALL_AT_REVERSALS:
                status = "stalled"
                stall_reason = "tab_toggle"
                break
            if toggle_reversals >= HINT_AT_REVERSALS and not toggle_hinted:
                toggle_hinted = True
                hint_counts["repeat"] += 1
                self._hint(agent_id, TOGGLE_HINT_TEXT)
            # The model never sees max_turns; when the configured number of
            # turns remains and it is still acting, say so once so it can close
            # out with an answer (default 2; E17b sweeps the timing).
            if not wrap_up_hinted and (max_turns - len(turns)) == wrap_up_turns_left:
                wrap_up_hinted = True
                hint_counts["wrap_up"] += 1
                self._hint_wrap_up(agent_id, wrap_up_turns_left)

            # A turn that dispatched nothing is normally the model's final
            # answer. Two exceptions stay honest instead of reporting success:
            # an unexecuted tool-call dialect gets a bounded corrective retry,
            # and a completely empty reply is recorded as empty_response.
            if not turn.get("command_results"):
                turns_without_commands += 1
                if (repair_attempts < max_repairs
                        and _looks_like_unexecuted_tool_call(final_response)):
                    repair_attempts += 1
                    hint_counts["protocol_repair"] += 1
                    self._hint_protocol_repair(agent_id, final_response)
                    continue
                status = "completed" if final_response.strip() else "empty_response"
                break
            if max_total_tokens is not None and (total_input + total_output) >= int(max_total_tokens):
                status = "budget"
                break

        summary = {
            "status": status,
            "turns": turns,
            "turn_count": len(turns),
            "final_response": final_response,
            "usage": {
                "input_tokens": total_input,
                "output_tokens": total_output,
                "cost": total_cost,
                "model": last_model,
                # Research 2026-12-18 (E10 gap): cache-inclusive prompt cost.
                "cache_read_tokens": total_cache_read,
                "cache_write_tokens": total_cache_write,
            },
            "elapsed_seconds": time.monotonic() - started,
            "hints": hint_counts,
            "stall_reason": stall_reason,
            "repeat_streak": repeat_streak,
            "target_repeat_streak": target_repeat_streak,
            "turns_without_commands": turns_without_commands,
        }
        # Issue #355: terminal live-lane marker, then release the lane.
        self.emit_event("run_ended", {"status": summary["status"],
                                      "turn_count": summary["turn_count"]})
        self.event_run_id = previous_run_id
        return summary

    def record_user_event(self, agent_id: str, content: str) -> None:
        """Persist an externally submitted user goal/world event (issue #340).

        The API entrypoint uses this instead of writing past actions itself so
        the runner stays the single owner of world-event recording (and the
        simulator/runner history shape stays uniform).
        """
        if self.past_actions_svc is not None:
            self.past_actions_svc.record_action(
                agent_id, "user", content, time_svc=self.time_svc)

    def _hint(self, agent_id: str, text: str) -> None:
        """Record one short corrective row the next rebuilt context shows.

        Hints travel the same user past-action channel as every other
        observation. Kept under ~100 chars where possible so they render fully.
        """
        if self.past_actions_svc is not None:
            self.past_actions_svc.record_action(
                agent_id, "user", text, time_svc=self.time_svc)

    def _hint_protocol_repair(self, agent_id: str, blob: str = "") -> None:
        """Feed one bounded corrective row back after an unexecuted tool call."""
        self._hint(agent_id, _protocol_repair_hint(blob))

    def _hint_wrap_up(self, agent_id: str, turns_left: int = 2) -> None:
        """Tell the model how many turns remain so it can close out with an answer."""
        self._hint(agent_id, _wrap_up_hint_text(turns_left))

    def _hint_repeat(self, agent_id: str, count: int = 4) -> None:
        """Nudge a model stuck re-running the same app on the same target."""
        self._hint(agent_id,
                   f"Same app target repeated {count}x: if it succeeded, report and stop")

    @staticmethod
    def _turn_target_key(turn: dict) -> Optional[str]:
        """One stable key per turn: the command plus the app target it touched.

        Deliberately ignores result payloads (content, byte counts, new note
        ids), so `rewrite hello.txt with a different haiku` still counts as a
        repeat of `write hello.txt` - the observed refinement loop.
        """
        parts = []
        for entry in turn.get("command_results") or []:
            if not isinstance(entry, dict):
                continue
            data = entry.get("data")
            if not isinstance(data, dict):
                continue
            target = (data.get("path") or data.get("tab_id")
                      or data.get("note_id") or data.get("alarm_id") or "")
            parts.append(f"{entry.get('command')}:{target}")
        return "|".join(parts) or None

    def _record_note_outcome(self, agent_id: str, action: str, note_id: str, **extra) -> None:
        """Persist a compact assistant past action for a note mutation.

        Issue #493: all four agent-facing note commands change persistent
        memory and the tab world, so each successful one leaves one bounded
        cause row (``note_result`` shape, ``app_id="__notes__"``) — the same
        way ``write_diary`` records its outcome. No title/body is stored, so
        rebuilt contexts stay lean.
        """
        if self.past_actions_svc is not None:
            self.past_actions_svc.record_action(
                agent_id, "assistant", json.dumps(note_result(action, note_id, **extra)),
                app_id="__notes__", time_svc=self.time_svc,
            )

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

    def _drop_command_block(self, response: str, brace_pos: int, end: int) -> tuple[str, int]:
        """Strip a recognized-but-rejected command's raw JSON from the response.

        The simulator consumes rejected blocks (it works on parsed items and
        never echoes the submitted JSON), but the runner used to leave the block
        in ``response``. On a full ``AgentRunner.run`` that leftover was then
        recorded again as a free-form assistant past action (issue #195). Mirror
        the consumption gate's replacement here so both paths consume the same
        text while the structured outcome recorded by the caller is preserved.
        Returns (new_response, next_i).
        """
        self._last_commands_mutated = True
        head = response[:brace_pos].rstrip()
        return (head + response[end:]).strip(), brace_pos

    def _handle_commands_in_order(
        self, response: str, agent, agent_id: str,
        *, _batch_state: Optional[dict] = None,
    ) -> tuple[str, Optional[float], list[dict], bool]:
        """Parse and dispatch recognized commands in textual order.

        Unified pass to keep runner execution order aligned with simulator
        (P0 drift fix 062). Multiple wait/wait_until commands: last wins.

        Returns (response, wait_seconds, visible_results, result_only):
        ``visible_results`` mirrors the simulator's ``{"type":"result"}``
        payloads (issue #063); ``result_only`` is True when the turn contained
        nothing but those injected results, so ``run()`` can avoid writing a
        duplicate free-form "response" past action.
        """
        import json as _json

        # Issue #232: _dispatch strips backslash escapes before quotes on a
        # whole-input command via the shared _unescape_input_quotes helper, so
        # `{\"command\": \"wait\", ...}` executes there. Production used to hand
        # that raw text straight to the brace scanner, where every escaped quote
        # kept in_string open and the block was silently skipped. Adopt the same
        # normalization — but only when the untouched text has no parseable
        # block: the shared scanner already handles escaped quotes *inside* JSON
        # string values (#067/#111), and blindly rewriting those would corrupt a
        # valid embedded `execute` action on this path.
        def _block_parses(text: str) -> bool:
            brace = text.find('{')
            if brace == -1:
                return False
            try:
                self._parse_json_block(text, brace)
                return True
            except (ValueError, json.JSONDecodeError):
                return False

        if isinstance(response, str):
            unescaped = unescape_input_quotes(response)
            if (unescaped != response
                    and not _block_parses(response)
                    and _block_parses(unescaped)):
                response = unescaped

        wait_seconds: Optional[float] = None
        # Issue #085: reset per-call so run() can tell whether this turn's
        # commands actually changed visible state (used to skip a redundant
        # post-command context rebuild/save on no-op responses).
        self._last_commands_mutated = False
        # Issue #275: a handler exception must emit the same in-turn context
        # row the simulator emits. _do_execute signals that path via this
        # flag; the execute branch below consumes it.
        self._last_execute_handler_exception = False
        # Issue #509: once a command block is consumed, the simulator's embedded
        # path dispatches only the extracted command objects and never records
        # the surrounding prose. Track whether anything was consumed so the same
        # contract can be applied to the returned response below.
        consumed_any = False
        # Issue #063: command outcomes that the simulator surfaces as explicit
        # result payloads must also be observable in the runner's returned
        # response/result, so a human stepping through sees the same data.
        visible_results: list[dict] = []
        injected_markers: list[str] = []
        # Issue #243/#439: the simulator accepts a whole-input JSON array as
        # one batch submission and dispatches every element, leaving no
        # wrapper text behind. The brace scan below would splice each object
        # out while keeping the array punctuation, so the residual became
        # the literal "[,]" (or "[, 5]") and run() persisted it as a junk
        # free-form assistant past action. Detect the array form up front:
        # dict elements run through this same method recursively (the
        # identical recognized-command path, including the #580 rejection),
        # non-object elements are consumed with the shared bounded error
        # the simulator records, and the whole array counts as consumed so
        # no punctuation or scalar text survives in the residual.
        _is_top_level = _batch_state is None
        if _batch_state is None:
            _batch_state = {
                "dispatched": 0,
                "seen": {},
                "skipped_cap": 0,
                "skipped_dup": 0,
            }

        def _emit_batch_guard_if_needed() -> None:
            if not _is_top_level:
                return
            if _batch_state["skipped_dup"] or _batch_state["skipped_cap"]:
                err = {
                    "type": "error",
                    "error": "command_batch_guard",
                    "dispatched": _batch_state["dispatched"],
                    "skipped_duplicates": _batch_state["skipped_dup"],
                    "skipped_over_cap": _batch_state["skipped_cap"],
                    "max_commands_per_turn": MAX_COMMANDS_PER_TURN,
                    "max_identical_per_turn": MAX_IDENTICAL_COMMANDS_PER_TURN,
                    "hint": (
                        "Stopped repeated or oversized command batch in this turn. "
                        f"Send only distinct commands needed (max {MAX_COMMANDS_PER_TURN} "
                        f"per turn, max {MAX_IDENTICAL_COMMANDS_PER_TURN} identical)."
                    ),
                }
                self._record_command_outcome(agent_id, err)
                visible_results.append({"command": "error", "data": err})

        stripped = response.strip() if isinstance(response, str) else ""
        if stripped.startswith("["):
            try:
                _array = _json.loads(stripped)
            except ValueError:
                _array = None
            if isinstance(_array, list):
                for _element in _array:
                    if isinstance(_element, dict):
                        (_sub_response, _sub_wait, _sub_visible,
                         _sub_only) = self._handle_commands_in_order(
                            _json.dumps(_element), agent, agent_id,
                            _batch_state=_batch_state)
                        if _sub_wait is not None:
                            wait_seconds = _sub_wait
                        visible_results.extend(_sub_visible)
                    else:
                        # Issue #439: consume the scalar with the same
                        # assistant outcome row the simulator records. Like
                        # the simulator, there is no in-turn error result for
                        # the scalar — it goes to history only — so the whole
                        # array still counts as consumed with no residual.
                        _err = array_element_error(_element)
                        self._record_command_outcome(agent_id, _err)
                _emit_batch_guard_if_needed()
                consumed_any = True
                self._last_commands_mutated = True
                return "", wait_seconds, visible_results, False
        # Issue #579/#580: one shared set with the simulator's embedded
        # extractor (core.agent.command_input), so the accepted input set
        # cannot drift again.
        recognized = RECOGNIZED_COMMANDS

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

            if not command:
                # Issue #317: a JSON object with no `command` field is the
                # simulator's advertised "agent receives input" form. Observe
                # it exactly as the shared builder does and consume the block so
                # the raw object cannot be persisted as a free-form action.
                item_text = _json.dumps(cmd_obj)
                ctx = self._build_agent_context(
                    agent_id, agent,
                    _stored_max_pa(agent))
                hidden = hidden_context_tabs(
                    getattr(agent, "show_notes", True),
                    getattr(agent, "show_diary", True))
                payload = input_command_payload(item_text, cmd_obj, ctx, hidden)
                visible_results.append({"command": "input", "data": payload})
                self._record_command_outcome(agent_id, input_past_action(payload))
                response, i = self._drop_command_block(response, brace_pos, end)
                continue

            if command not in recognized:
                # Issue #580: a present-but-unrecognized command name is an
                # observable rejection, not silent prose. Consume the block
                # (so run() cannot persist it as a free-form response row),
                # surface the shared Unknown-command error in-turn and record
                # the same assistant past action as the simulator. Slash-
                # prefixed names stay inert here — as the same unknown error
                # the simulator emits — rather than aliasing on one path.
                err = unknown_command_error(command)
                raw_cmd = str(cmd_obj.get("command", "")).strip()
                if self.agent_app_mgr is not None and raw_cmd:
                    app_rec = self.agent_app_mgr.get_agent_app(agent_id, raw_cmd)
                    if app_rec is not None and app_rec.is_enabled:
                        err["hint"] = (
                            f"'{raw_cmd}' is an app, not a top-level command. Wrap it in execute: "
                            f'{{"command": "execute", "app_id": "{raw_cmd}", "action": {{"<param>": "<value>"}}}}.'
                        )
                if "hint" not in err and raw_cmd:
                    first_tok = raw_cmd.split()[0].lower()
                    if " " in raw_cmd or first_tok in (
                        "python", "python3", "pytest", "bash", "sh", "ls", "cat",
                        "git", "grep", "find", "npm", "node", "pip", "pip3",
                    ):
                        err["hint"] = (
                            "To run a shell command, wrap it in the terminal app: "
                            f'{{"command": "execute", "app_id": "terminal", "action": {{"command": {json.dumps(raw_cmd)}}}}}.'
                        )
                self._record_command_outcome(agent_id, err)
                visible_results.append({"command": "error", "data": err})
                response, i = self._drop_command_block(response, brace_pos, end)
                continue

            if _batch_state["dispatched"] >= MAX_COMMANDS_PER_TURN:
                _batch_state["skipped_cap"] += 1
                consumed_any = True
                response, i = self._drop_command_block(response, brace_pos, end)
                continue

            _sig = _json.dumps(cmd_obj, sort_keys=True, default=str)
            _sig_count = _batch_state["seen"].get(_sig, 0) + 1
            if _sig_count > MAX_IDENTICAL_COMMANDS_PER_TURN:
                _batch_state["skipped_dup"] += 1
                consumed_any = True
                response, i = self._drop_command_block(response, brace_pos, end)
                continue
            _batch_state["seen"][_sig] = _sig_count
            _batch_state["dispatched"] += 1

            handler = self._COMMAND_HANDLERS[command]
            effect = handler(self, cmd_obj, agent, agent_id, visible_results)
            if effect is not None and effect.drop_block:
                response, i = self._drop_command_block(response, brace_pos, end)
                continue

            consumed_any = True
            self._last_commands_mutated = True
            replacement = response[:brace_pos].rstrip()
            if effect is not None:
                if effect.wait_seconds is not None:
                    wait_seconds = effect.wait_seconds
                if effect.injected is not None:
                    injected_markers.append(effect.injected)
                    if replacement:
                        replacement += "\n"
                    replacement += effect.injected
            response = (replacement + response[end:]).strip()
            i = len(replacement)

        # Issue #063: a turn made only of injected command results must not also
        # be recorded as a free-form "response" row (issue #035) — the dedicated
        # past actions above already carry the observable payload.
        #
        # Issue #250: the markers are internal plumbing, not agent text. Strip
        # them from the RETURNED response (previously only a local `residual`
        # copy was cleaned), so run() can never persist a `[write_diary result]`
        # / `[list_diary result]` token into __past_actions__ the way the
        # simulator never does.
        #
        # Issue #509: once any command block is consumed, the surrounding prose
        # is dropped too. The simulator's embedded path dispatches only the
        # extracted command objects and never writes the prose as an assistant
        # row; keeping it here made production persist a runner-only
        # `summary="response"` row (and return it to API callers).
        _emit_batch_guard_if_needed()
        cleaned = "" if consumed_any else response
        for marker in injected_markers:
            cleaned = cleaned.replace(marker, "", 1)
        result_only = bool(injected_markers) and not cleaned.strip()
        return cleaned, wait_seconds, visible_results, result_only

    def _command_config(self, cmd_obj, agent, agent_id, visible_results) -> _CommandEffect | None:
        raw_max = cmd_obj.get("max_past_actions")
        if raw_max is None:
            err = error_result("max_past_actions required for config command")
            self._record_command_outcome(agent_id, err)
            visible_results.append({"command": "error", "data": err})
            return _DROP_COMMAND
        try:
            new_val = int(raw_max)
        except (TypeError, ValueError):
            new_val = -1  # mirrors simulator's non-int rejection (issue #042)
        range_error = past_actions_error(new_val)
        if range_error:
            # Mirror the simulator's structured error so the outcome is
            # observable in __past_actions__ instead of log-only. Both
            # bounds come from the shared command_input contract (#058).
            err = error_result(range_error)
            self._record_command_outcome(agent_id, err)
            # Issue #239: the simulator also emits an in-turn error
            # result; surface the same bounded payload here so a human
            # or API observer sees the rejection on the production path.
            visible_results.append({"command": "error", "data": err})
            logger.warning("Config command rejected: %s", range_error)
            return _DROP_COMMAND
        if not getattr(agent, "agent_can_change_max_past_actions", False):
            err = error_result("Agent not allowed to change max_past_actions")
            self._record_command_outcome(agent_id, err)
            visible_results.append({"command": "error", "data": err})
            logger.warning("Config command rejected: agent not allowed to change max_past_actions")
            return _DROP_COMMAND
        self.agent_mgr.update_agent(agent.agent_id, max_past_actions=new_val)
        agent.max_past_actions = new_val
        logger.info("Agent %s updated max_past_actions to %d via config command", agent.agent_id, new_val)
        self._record_command_outcome(
            agent_id, {"status": "updated", "max_past_actions": new_val})
        # Issue #180: the simulator surfaces a result for config; mirror
        # it in command_results so a production observer sees it too.
        visible_results.append({"command": "config", "data":
            {"status": "updated", "max_past_actions": new_val}})

    def _command_set_time(self, cmd_obj, agent, agent_id, visible_results) -> _CommandEffect | None:
        # Issue #334: the clock jump is replayable on the production
        # path too. Delegate to the shared TimeService (it already
        # validates: #303/#505) and record one bounded outcome row,
        # mirroring the simulator's set_time branch exactly.
        if self.time_svc is None:
            err = service_unavailable_error("time")
            self._record_command_outcome(agent_id, err)
            visible_results.append({"command": "error", "data": err})
            return _DROP_COMMAND
        real_epoch = cmd_obj.get("real_epoch")
        agent_epoch = cmd_obj.get("agent_epoch")
        ratio_val = cmd_obj.get("ratio")
        if real_epoch is None and agent_epoch is None and ratio_val is None:
            err = error_result(
                "At least one field required: real_epoch, agent_epoch, ratio")
            self._record_command_outcome(agent_id, err)
            visible_results.append({"command": "error", "data": err})
            return _DROP_COMMAND
        if ratio_val is not None:
            # Mirror the REST route's float() coercion so a numeric
            # string is accepted identically on both command paths.
            try:
                ratio_val = float(ratio_val)
            except (TypeError, ValueError):
                err = error_result("Ratio must be a number")
                self._record_command_outcome(agent_id, err)
                visible_results.append({"command": "error", "data": err})
                return _DROP_COMMAND
        try:
            cfg = self.time_svc.set_config(
                real_epoch=real_epoch,
                agent_epoch=agent_epoch,
                ratio=ratio_val,
            )
        except (TypeError, ValueError) as exc:
            err = error_result(str(exc) or "Invalid time config")
            self._record_command_outcome(agent_id, err)
            visible_results.append({"command": "error", "data": err})
            return _DROP_COMMAND
        outcome = {
            "success": True,
            "real_epoch": cfg.real_epoch,
            "agent_epoch": cfg.agent_epoch,
            "ratio": cfg.ratio,
        }
        logger.info("Agent %s set clock via set_time command (ratio=%s)",
                    agent_id, cfg.ratio)
        self._record_command_outcome(agent_id, outcome)
        visible_results.append({"command": "set_time", "data": outcome})

    def _command_create_note(self, cmd_obj, agent, agent_id, visible_results) -> _CommandEffect | None:
        # Issue #264: enter the recognized branch even when the service
        # is absent and emit the simulator's bounded error, instead of
        # dropping the command and persisting its raw JSON.
        if self.notes_manager is None:
            err = service_unavailable_error("notes")
            visible_results.append({"command": "error", "data": err})
            return _DROP_COMMAND
        # Match simulator semantics: optional max_interactions with the
        # notes-manager default (10) when absent or not an int (#029),
        # clamped to a sane ceiling so notes cannot be made immortal
        # (#258). Titles are bounded like tab labels (#251).
        title = truncate_note_title(cmd_obj.get("title", ""))
        content = str(cmd_obj.get("content", "") or "")
        max_int = clamp_note_lifetime(cmd_obj.get("max_interactions", 1000))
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
        self._record_note_outcome(agent_id, "created", note_id)
        visible_results.append({"command": "create_note", "data":
            note_result("created", note_id)})

    def _command_edit_note(self, cmd_obj, agent, agent_id, visible_results) -> _CommandEffect | None:
        if self.notes_manager is None:
            err = service_unavailable_error("notes")
            visible_results.append({"command": "error", "data": err})
            return _DROP_COMMAND
        note_id = cmd_obj.get("note_id", "")
        content = cmd_obj.get("content")
        title = cmd_obj.get("title")
        # Issue #192: coerce before the falsy check exactly as the
        # simulator does, so a non-string id cannot reach SQLite and a
        # coerced-but-unknown id takes the same "not found" branch.
        if note_id is not None:
            note_id = str(note_id)
        if content is None:
            err = error_result("content required for edit_note")
            visible_results.append({"command": "error", "data": err})
            self._record_command_outcome(agent_id, err)
            self._last_commands_mutated = True
        elif not note_id:
            err = error_result("note_id required for edit_note")
            visible_results.append({"command": "error", "data": err})
        else:
            # Issue #144: only mutate notes owned by the acting agent.
            if self.notes_manager.get_note(note_id, agent_id) is None:
                err = error_result(f"Note '{note_id}' not found")
                visible_results.append({"command": "error", "data": err})
            else:
                # Issue #251: bound the stored title like tab labels.
                stored_title = truncate_note_title(title) if title is not None else None
                self.notes_manager.update_note(note_id, content=str(content), title=stored_title, agent_id=agent_id)
                tab = self._find_note_tab(agent_id, note_id)
                if tab:
                    self.app_tab_mgr.refresh_interface(tab.id, agent_id=agent_id)
                logger.info("Agent %s wrote to note %s", agent_id, note_id)
                self._record_note_outcome(agent_id, "updated", note_id)
                visible_results.append({"command": "edit_note", "data":
                    note_result("updated", note_id)})

    def _command_reset_note_lifetime(self, cmd_obj, agent, agent_id, visible_results) -> _CommandEffect | None:
        if self.notes_manager is None:
            err = service_unavailable_error("notes")
            visible_results.append({"command": "error", "data": err})
            return _DROP_COMMAND
        note_id = cmd_obj.get("note_id", "")
        # Issue #192: same str() coercion as the simulator.
        if note_id is not None:
            note_id = str(note_id)
        max_int = parse_note_lifetime(cmd_obj.get("max_interactions"))
        if max_int is None:
            err = error_result("max_interactions must be an integer for reset_note_lifetime")
            visible_results.append({"command": "error", "data": err})
            self._record_command_outcome(agent_id, err)
            self._last_commands_mutated = True
        elif not note_id:
            err = error_result("note_id required for reset_note_lifetime")
            visible_results.append({"command": "error", "data": err})
        else:
            # Issue #144: owner-scoped like edit_note above.
            if self.notes_manager.get_note(note_id, agent_id) is None:
                err = error_result(f"Note '{note_id}' not found")
                visible_results.append({"command": "error", "data": err})
            else:
                self.notes_manager.extend_note(note_id, max_interactions=max_int, agent_id=agent_id)
                tab = self._find_note_tab(agent_id, note_id)
                if tab:
                    self.app_tab_mgr.refresh_interface(tab.id, agent_id=agent_id)
                logger.info("Agent %s extended note %s to %d max interactions", agent_id, note_id, max_int)
                self._record_note_outcome(agent_id, "extended", note_id, max_interactions=max_int)
                visible_results.append({"command": "reset_note_lifetime", "data":
                    note_result("extended", note_id, max_interactions=max_int)})

    def _command_delete_note(self, cmd_obj, agent, agent_id, visible_results) -> _CommandEffect | None:
        if self.notes_manager is None:
            err = service_unavailable_error("notes")
            visible_results.append({"command": "error", "data": err})
            return _DROP_COMMAND
        note_id = cmd_obj.get("note_id", "")
        # Issue #192: same str() coercion as the simulator.
        if note_id is not None:
            note_id = str(note_id)
        # Issue #209 (re-applied #147): explicit validation, same error
        # payloads as the simulator, surfaced in visible_results.
        if not note_id:
            err = error_result("note_id required for delete_note")
            visible_results.append({"command": "error", "data": err})
        else:
            # Issue #144: owner-scoped like edit_note above.
            if self.notes_manager.get_note(note_id, agent_id) is None:
                err = error_result(f"Note '{note_id}' not found")
                visible_results.append({"command": "error", "data": err})
            else:
                self.notes_manager.delete_note(note_id, agent_id=agent_id)
                # Issue #138: the simulator closes every open __note__
                # tab bound to this note id. Mirror that here so the
                # runner never leaves orphan tabs rendering a deleted
                # note (agent.md testing rule #3: simulator is the
                # contract). Snapshot the list since close_tab mutates
                # the open-tab set.
                for rec in list(self.app_tab_mgr.list_open_apps(agent_id)):
                    if rec.app_id == "__note__":
                        try:
                            params = json.loads(rec.params) if rec.params else {}
                        except (ValueError, TypeError):
                            continue
                        if params.get("note_id") == note_id:
                            try:
                                self.app_tab_mgr.close_tab(rec.id, agent_id=agent_id)
                            except ValueError:
                                pass
                logger.info("Agent %s deleted note %s", agent_id, note_id)
                self._record_note_outcome(agent_id, "deleted", note_id)
                visible_results.append({"command": "delete_note", "data":
                    note_result("deleted", note_id)})

    def _command_list_notes(self, cmd_obj, agent, agent_id, visible_results) -> _CommandEffect | None:
        # Issue #457: the __note__ tab's truncation marker promises
        # "full content via list_notes" — this command is that recovery
        # path, mirroring list_diary's bounded payload on both paths.
        if self.notes_manager is None:
            err = service_unavailable_error("notes")
            visible_results.append({"command": "error", "data": err})
            return _DROP_COMMAND
        result = self.notes_manager.list_notes_command_payload(agent_id)
        if self.past_actions_svc is not None:
            self.past_actions_svc.record_action(
                agent_id, "assistant", json.dumps(result),
                app_id="__notes__",
                time_svc=self.time_svc,
            )
        visible_results.append({"command": "list_notes", "data": result})
        injected = "[list_notes result] " + json.dumps(result, ensure_ascii=False)
        logger.info("Agent %s listed notes", agent_id)
        return _CommandEffect(injected=injected)

    def _command_write_diary(self, cmd_obj, agent, agent_id, visible_results) -> _CommandEffect | None:
        if self.diary_svc is None:
            err = service_unavailable_error("diary")
            visible_results.append({"command": "error", "data": err})
            return _DROP_COMMAND
        content = cmd_obj.get("content")
        if content is not None:
            result = self.diary_svc.append_diary(
                agent_id, str(content), time_svc=self.time_svc)
            # Issue #074: the simulator surfaces append_diary's result
            # in-turn and records it as a past action; production used
            # to swallow it. Mirror that here so a human stepping
            # through sees the same outcome in both paths. append_diary
            # returns only success/date/type/summary (no entry content),
            # so the injected text and past action stay bounded.
            if self.past_actions_svc is not None:
                self.past_actions_svc.record_action(
                    agent_id, "assistant", json.dumps(result),
                    app_id="__diary__", time_svc=self.time_svc,
                )
            visible_results.append({"command": "write_diary", "data": result})
            injected = "[write_diary result] " + json.dumps(result, ensure_ascii=False)
            logger.info("Agent %s wrote diary entry", agent_id)
            return _CommandEffect(injected=injected)
        else:
            return _DROP_COMMAND

    def _command_list_diary(self, cmd_obj, agent, agent_id, visible_results) -> _CommandEffect | None:
        if self.diary_svc is None:
            err = service_unavailable_error("diary")
            visible_results.append({"command": "error", "data": err})
            return _DROP_COMMAND
        date = cmd_obj.get("date")
        # Issue #203: one bounded payload for both dispatch paths. The
        # helper caps the entry count in SQL, keeps the #073 per-entry
        # truncation, and exposes total_count/truncated so an omitted
        # entry is observable instead of silently disappearing.
        result = self.diary_svc.list_diary_command_payload(agent_id, date=date)
        if self.past_actions_svc is not None:
            # No summary: the JSON payload itself is the observable
            # content in the rebuilt __past_actions__ tab (summary
            # would hide it behind the literal word "list_diary").
            self.past_actions_svc.record_action(
                agent_id, "assistant", json.dumps(result),
                app_id="__diary__",
                time_svc=self.time_svc,
            )
        # Issue #063: mirror the simulator's {"type":"result"} payload
        # so the listed entries are observable in-turn instead of
        # vanishing with the consumed command. Per-entry content[:2000]
        # truncation is kept, so this stays bounded.
        visible_results.append({"command": "list_diary", "data": result})
        injected = "[list_diary result] " + json.dumps(result, ensure_ascii=False)
        logger.info("Agent %s listed diary entries%s", agent_id, f" for {date}" if date else "")
        return _CommandEffect(injected=injected)

    def _command_set_alarm(self, cmd_obj, agent, agent_id, visible_results) -> _CommandEffect | None:
        if self.alarm_svc is None:
            err = service_unavailable_error("alarm")
            visible_results.append({"command": "error", "data": err})
            return _DROP_COMMAND
        alarm_time = cmd_obj.get("time")
        if not alarm_time:
            # Match simulator: time is required; emit an observable
            # warning instead of silently swallowing the JSON block.
            logger.warning("Agent %s sent set_alarm without a time (command ignored)", agent_id)
            err = error_result("time required for set_alarm")
            self._record_command_outcome(agent_id, err)
            visible_results.append({"command": "error", "data": err})
            return _DROP_COMMAND
        else:
            alarm_time = normalize_alarm_time(alarm_time)
            message = normalize_alarm_message(cmd_obj.get("message"))
            time_type = normalize_time_type(cmd_obj.get("time_type", "agent"))
            try:
                result = self.alarm_svc.set_alarm(agent_id, alarm_time, time_type=time_type, message=message)
            except (TypeError, ValueError):
                # Issue #172: a non-string or unparseable time is an
                # observable error, never a raised exception that kills
                # the turn (mirrors wait_until's bounded error path).
                logger.warning("Agent %s sent invalid set_alarm time: %s", agent_id, alarm_time)
                err = error_result(f"Invalid time format: {alarm_time}")
                self._record_command_outcome(agent_id, err)
                visible_results.append({"command": "error", "data": err})
            else:
                if result:
                    logger.info("Agent %s set alarm %s at %s (%s): %s", agent_id, result, alarm_time, time_type, message)
                    outcome = {
                        "success": True, "alarm_id": result,
                        "time": alarm_time, "message": message,
                    }
                    self._record_command_outcome(agent_id, outcome)
                    visible_results.append({"command": "set_alarm", "data": outcome})
                else:
                    logger.warning("Agent %s attempted to set alarm in the past: %s", agent_id, alarm_time)
                    err = error_result("Alarm time is in the past")
                    self._record_command_outcome(agent_id, err)
                    visible_results.append({"command": "error", "data": err})

    def _command_acknowledge_alarm(self, cmd_obj, agent, agent_id, visible_results) -> _CommandEffect | None:
        if self.alarm_svc is None:
            err = service_unavailable_error("alarm")
            # The simulator records this absence outcome as a past action
            # (its acknowledge_alarm branch), unlike the other services.
            self._record_command_outcome(agent_id, err)
            visible_results.append({"command": "error", "data": err})
            return _DROP_COMMAND
        alarm_id = cmd_obj.get("alarm_id")
        if alarm_id is None:
            err = error_result("alarm_id required")
            self._record_command_outcome(agent_id, err)
            visible_results.append({"command": "error", "data": err})
            return _DROP_COMMAND
        else:
            alarm_id = str(alarm_id)
            # Issue #145: only the owning agent can acknowledge.
            if self.alarm_svc.acknowledge_alarm(alarm_id, agent_id):
                logger.info("Agent %s acknowledged alarm %s", agent_id, alarm_id)
                outcome = {
                    "success": True, "alarm_id": alarm_id, "status": "acknowledged",
                }
                self._record_command_outcome(agent_id, outcome)
                visible_results.append({"command": "acknowledge_alarm", "data": outcome})
            else:
                err = error_result(f"Alarm '{alarm_id}' not found")
                self._record_command_outcome(agent_id, err)
                visible_results.append({"command": "error", "data": err})

    def _command_wait(self, cmd_obj, agent, agent_id, visible_results) -> _CommandEffect | None:
        wait_seconds = None
        payload = wait_duration_outcome(cmd_obj.get("duration"))
        if "duration_seconds" in payload:
            wait_seconds = payload["duration_seconds"]
            logger.info("Agent %s requested wait of %.1f seconds", agent_id, wait_seconds)
        self._record_command_outcome(agent_id, payload)
        label = "error" if "error" in payload else "wait"
        visible_results.append({"command": label, "data": payload})
        return _CommandEffect(wait_seconds=wait_seconds)

    def _command_wait_until(self, cmd_obj, agent, agent_id, visible_results) -> _CommandEffect | None:
        wait_seconds = None
        target_str = cmd_obj.get("time")
        if not target_str:
            err = error_result("time required for wait_until")
            self._record_command_outcome(agent_id, err)
            visible_results.append({"command": "error", "data": err})
            return _DROP_COMMAND
        target_str = coerce_time_value(target_str)
        try:
            payload = wait_until_outcome(
                target_str, cmd_obj.get("time_type", "agent"), self.time_svc,
            )
        except Exception:
            logger.warning("Agent %s sent invalid wait_until time: %s", agent_id, target_str)
            payload = error_result(f"Invalid time format: {target_str}")
        if "duration_seconds" in payload:
            wait_seconds = payload["duration_seconds"]
        self._record_command_outcome(agent_id, payload)
        label = "error" if "error" in payload else "wait_until"
        visible_results.append({"command": label, "data": payload})
        return _CommandEffect(wait_seconds=wait_seconds)

    def _command_execute(self, cmd_obj, agent, agent_id, visible_results) -> _CommandEffect | None:
        wait_seconds = None
        outcome = self._do_execute(cmd_obj, agent_id)
        if outcome is not None:
            # Issue #418: the label travels out of _do_execute — a
            # handler-produced error dict stays "execute" (as in the
            # simulator), while dispatch denials read as "error".
            # Issue #229: the simulator also stamps a top-level app_id
            # on execute results; share that wrapper so production
            # observers can attribute a command_result to its app.
            label, result_data = outcome
            entry = command_result(
                label, result_data, app_id=cmd_obj.get("app_id", ""))
            if _result_is_failure(result_data):
                # E4c prerequisite: keep the model-supplied params of a failed
                # execute so the run-event lane can persist the exact shape
                # that produced the error (empty path, wrong key) instead of
                # counting it through the saved-context proxy. ``cmd_obj`` is
                # the normalized command the model sent; ``_do_execute`` does
                # not mutate it (it copies via strip_reserved_action_keys).
                entry["params"] = _bounded_params_for_event(
                    {k: v for k, v in cmd_obj.items() if k != "command"})
            visible_results.append(entry)
            # Issue #313: the shared funnel normalized the app-emitted
            # _wait_seconds into result_data; schedule the same pause
            # the wait command would, with an identical outcome row so
            # both paths record the pause in past actions.
            if label == "execute":
                _app_wait = is_positive_duration(result_data.get("_wait_seconds"))
                if _app_wait is not None:
                    wait_seconds = _app_wait
                    _wait_outcome = {
                        "status": "finished_waiting",
                        "duration_seconds": _app_wait,
                    }
                    self._record_command_outcome(agent_id, _wait_outcome)
                    visible_results.append({"command": "wait", "data": _wait_outcome})
            # Issue #275: the simulator emits a refreshed-context row
            # after a handler fault; mirror it here (same shape as the
            # runner's own in-turn context rows, no alarm banner).
            if self._last_execute_handler_exception:
                self._last_execute_handler_exception = False
                ctx = self._build_agent_context(
                    agent_id, agent,
                    _stored_max_pa(agent))
                visible_results.append(
                    {"command": "context", "data": {"content": ctx}})
        return _CommandEffect(wait_seconds=wait_seconds)

    def _command_open_app(self, cmd_obj, agent, agent_id, visible_results) -> _CommandEffect | None:
        result_data = self._do_open_app(cmd_obj, agent_id)
        if result_data is not None:
            visible_results.append(command_result("open", result_data))

    def _command_close_tab(self, cmd_obj, agent, agent_id, visible_results) -> _CommandEffect | None:
        result_data = self._do_close_tab(cmd_obj, agent_id)
        if result_data is not None:
            visible_results.append(command_result("close", result_data))

    def _command_hide_tab(self, cmd_obj, agent, agent_id, visible_results) -> _CommandEffect | None:
        result_data = self._do_hide_tab(cmd_obj, agent_id, hidden=True)
        if result_data is not None:
            visible_results.append(command_result("hide", result_data))

    def _command_unhide_tab(self, cmd_obj, agent, agent_id, visible_results) -> _CommandEffect | None:
        result_data = self._do_hide_tab(cmd_obj, agent_id, hidden=False)
        if result_data is not None:
            visible_results.append(command_result("unhide", result_data))

    def _command_context(self, cmd_obj, agent, agent_id, visible_results) -> _CommandEffect | None:
        # Issue #280: mirror the simulator's observation command. The
        # full context is returned in-turn; only the compact #087 marker
        # is persisted so repeated observation cannot duplicate the
        # whole world into __past_actions__.
        ctx = self._build_agent_context(
            agent_id, agent,
            _stored_max_pa(agent))
        visible_results.append({"command": "context", "data": {"content": ctx}})
        self._record_command_outcome(agent_id, context_observation(ctx))

    def _command_tabs(self, cmd_obj, agent, agent_id, visible_results) -> _CommandEffect | None:
        tabs = [
            {"tab_id": t.id, "app_id": t.app_id, "tab_label": t.tab_label,
             "is_persistent": t.is_persistent,
             "is_hidden": bool(getattr(t, "is_hidden", False))}
            for t in self.app_tab_mgr.list_open_apps(agent_id)
        ]
        visible_results.append({"command": "tabs", "data": tabs})
        self._record_command_outcome(agent_id, tabs_observation(tabs))

    def _command_apps(self, cmd_obj, agent, agent_id, visible_results) -> _CommandEffect | None:
        registry = getattr(self.app_tab_mgr, "_app_registry", None)
        apps = [
            {"app_id": a.app_id, "name": a.name,
             "description": a.description, "icon": a.icon}
            for a in (registry.list_available_apps() if registry else [])
        ]
        visible_results.append({"command": "apps", "data": apps})
        self._record_command_outcome(agent_id, apps_observation(apps))

    def _command_help(self, cmd_obj, agent, agent_id, visible_results) -> _CommandEffect | None:
        help_data = help_catalog()
        visible_results.append({"command": "help", "data": help_data})
        self._record_command_outcome(
            agent_id, help_observation(len(help_data)))

    def _command_quit(self, cmd_obj, agent, agent_id, visible_results) -> _CommandEffect | None:
        # The simulator's quit is a REPL control signal; production has
        # no session to exit. Consume the block (no durable state) so the
        # raw shortcut never becomes an assistant past action (#280).

        return None

    _COMMAND_HANDLERS = {
        "config": _command_config,
        "set_time": _command_set_time,
        "create_note": _command_create_note,
        "edit_note": _command_edit_note,
        "reset_note_lifetime": _command_reset_note_lifetime,
        "delete_note": _command_delete_note,
        "list_notes": _command_list_notes,
        "write_diary": _command_write_diary,
        "list_diary": _command_list_diary,
        "set_alarm": _command_set_alarm,
        "acknowledge_alarm": _command_acknowledge_alarm,
        "wait": _command_wait,
        "wait_until": _command_wait_until,
        "execute": _command_execute,
        "run": _command_execute,
        "open_app": _command_open_app,
        "open": _command_open_app,
        "close_tab": _command_close_tab,
        "close": _command_close_tab,
        "hide_tab": _command_hide_tab,
        "hide": _command_hide_tab,
        "unhide_tab": _command_unhide_tab,
        "unhide": _command_unhide_tab,
        "context": _command_context,
        "tabs": _command_tabs,
        "apps": _command_apps,
        "help": _command_help,
        "quit": _command_quit,
        "exit": _command_quit,
    }

    def _latest_tab_label(self, agent_id: str, app_id: str) -> Optional[str]:
        """Label of the newest open tab for app_id, used to refresh it.

        Handlers persist their execute result into the tab only when the
        action carries a label; the runner therefore reuses the label the tab
        was opened with when the model omitted one.
        """
        tabs = [t for t in self.app_tab_mgr.list_open_apps(agent_id)
                if t.app_id == app_id]
        return tabs[-1].tab_label if tabs else None

    def _find_note_tab(self, agent_id: str, note_id: str):
        import json as _json
        for rec in self.app_tab_mgr.list_open_apps(agent_id):
            if rec.app_id == "__note__":
                try:
                    params = _json.loads(rec.params) if rec.params else {}
                except (ValueError, TypeError):
                    # Issues #294/#426: a corrupt params blob must not break
                    # the turn; skip the tab like the guarded sync paths (and
                    # the simulator) do.
                    continue
                if params.get("note_id") == note_id:
                    return rec
        return None

    @staticmethod
    def _parse_json_block(text: str, start: int) -> tuple[dict, int]:
        # Delegate to the shared scanner (issue #067). The runner historically
        # quoted bare keys here, so opt in to that behavior explicitly.
        return _parse_json_block_shared(text, start, fix_keys=True)

    def _do_execute(self, cmd: dict, agent_id: str) -> Optional[tuple]:
        # Issue #418: the caller must stamp handler-produced results with
        # "execute" while dispatch-level denials read as "error" (issue
        # #239). Re-deriving the label from the payload at the call site
        # mislabels a handler that legitimately returns an error dict, so
        # the label travels out of here explicitly: ("error", err) for
        # denials, ("execute", handler_result) for real handler results.
        app_id = cmd.get("app_id", "")
        # Issue #485: share the open path's coercion so a non-string id
        # takes the bounded denial path instead of AttributeError.
        app_id = coerce_app_id(app_id)
        action = cmd.get("action", cmd.get("params", {}))
        if not isinstance(action, dict):
            action = {}
        # Strip model-supplied harness keys before injecting trusted values;
        # setdefault would let a spoofed key win (issue #107).
        action = strip_reserved_action_keys(action)

        action["agent_id"] = agent_id
        tab_label = cmd.get("tab_label")
        # Stamp whether the label was model-explicit: the latest-tab reuse
        # below is a convenience candidate, not a routing decision. Handlers
        # that own per-file tabs (read_from_file) use this to avoid silently
        # overwriting a different file's tab with an auto-reused label.
        action["_tab_label_explicit"] = bool(tab_label)
        if not tab_label:
            # Reuse the open tab's label so the handler's normal _update_tabs
            # path refreshes it with this result (unlabeled executes left tabs
            # stale at "Not executed yet").
            tab_label = self._latest_tab_label(agent_id, app_id)
        if tab_label:
            action["_tab_label"] = tab_label

        if self.agent_app_mgr is not None and (app_id is None or not app_id.startswith("__")):
            record = self.agent_app_mgr.get_agent_app(agent_id, app_id)
            if record is None or not record.is_enabled:
                logger.warning("Agent %s tried to execute uninstalled/disabled app '%s'", agent_id, app_id)
                # A tab id or tab label (e.g. read_from_file-2) passed as app_id
                # is a targeting confusion, not a missing app: give the exact
                # valid execute payload.
                open_tabs = self.app_tab_mgr.list_open_apps(agent_id)
                label_tab = next((tab for tab in open_tabs if tab.tab_label == app_id), None)
                if any(tab.id == app_id for tab in open_tabs):
                    err = error_result(
                        f"'{app_id}' is a tab id, not an app id. To close it use "
                        f'{{"command": "close_tab", "tab_id": "{app_id}"}}; to run '
                        "its app use the app id shown in the tab header.")
                elif label_tab is not None:
                    err = error_result(
                        f"'{app_id}' is a tab label, not an app id. Use "
                        f'{{"command": "execute", "app_id": "{label_tab.app_id}", '
                        f'"tab_label": "{app_id}", "action": {{"<param>": "<value>"}}}}.')
                else:
                    import re as _re
                    base_app = _re.sub(r"-\d+$", "", app_id or "")
                    base_rec = (
                        self.agent_app_mgr.get_agent_app(agent_id, base_app)
                        if base_app and base_app != app_id
                        else None
                    )
                    if base_rec is not None and base_rec.is_enabled:
                        err = error_result(
                            f"'{app_id}' looks like a tab label, not an app id. Use "
                            f'{{"command": "execute", "app_id": "{base_app}", '
                            f'"action": {{"<param>": "<value>"}}}}.')
                    else:
                        err = error_result(f"App '{app_id}' is not installed or not enabled for this agent")
                if self.past_actions_svc is not None:
                    self.past_actions_svc.record_action(
                        agent_id, "assistant", json.dumps(err),
                        app_id=app_id,
                        time_svc=self.time_svc,
                    )
                # Issue #239: return the bounded error dict so the caller can
                # surface it in command_results (the simulator emits the same
                # error on its in-turn channel).
                return "error", err
            if record.config:
                try:
                    config = json.loads(record.config)
                    action["_app_config"] = config
                except (json.JSONDecodeError, TypeError):
                    pass

        handler = self.app_tab_mgr.get_handler(app_id)
        if handler is None:
            logger.warning("No handler for app '%s'", app_id)
            err = error_result(f"No handler registered for app: {app_id}")
            if self.past_actions_svc is not None:
                self.past_actions_svc.record_action(
                    agent_id, "assistant", json.dumps(err),
                    app_id=app_id,
                    time_svc=self.time_svc,
                )
            return "error", err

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
            # The simulator emits a result payload for the handler-exception
            # path too (the bounded error dict), so mirror it (issue #180).
            # Issue #275: flag the exception path so the caller appends the
            # same in-turn context row the simulator emits after the fault.
            self._last_execute_handler_exception = True
            return "error", result
        # Issue #582: a buggy/third-party handler may return a non-dict
        # (None, list, str) instead of raising. process_tab_operations and
        # result.get(...) below assume a dict, so without this guard one bad
        # return aborts the whole turn with AttributeError on both paths
        # (the #047 handler-exception isolation only covers raises). Convert
        # to the same bounded observable error shape, skip tab operations
        # from a result that was never produced, and keep the turn alive.
        if not isinstance(result, dict):
            err_msg = f"handler returned non-dict result: {type(result).__name__}"
            logger.warning(
                "Handler for app '%s' returned non-dict result (agent %s)",
                app_id, agent_id,
            )
            result = {
                "success": False,
                "error": err_msg,
                "app_id": app_id,
            }
            if self.past_actions_svc is not None:
                self.past_actions_svc.record_action(
                    agent_id, "assistant", json.dumps(result),
                    app_id=app_id,
                    summary="execute_handler_exception",
                    time_svc=self.time_svc,
                )
            # Same in-turn refresh contract as the handler-exception path.
            self._last_execute_handler_exception = True
            return "error", result
        dropped_tab_updates, _app_wait = self.app_tab_mgr.process_tab_operations(result, agent_id)
        # Issue #507: surface a dropped tab update observably instead of
        # reporting success with no effect.
        if dropped_tab_updates:
            result["_dropped_tab_updates"] = dropped_tab_updates
        # Issue #313: normalize the advertised primitive once in the shared
        # funnel so both paths schedule the identical pause.
        if _app_wait is not None:
            result["_wait_seconds"] = _app_wait
        if self.past_actions_svc is not None:
            # Issue #169: honor the app's documented get_action_summary() hook in
            # this dispatch path too (the simulator mirrors this exactly). The
            # default hook returns the magic result key, so legacy apps are
            # unchanged; a buggy override must not abort the agent's turn.
            try:
                summary = handler.get_action_summary(action, result)
            except Exception:
                logger.exception(
                    "get_action_summary() failed for app '%s' (agent %s)",
                    app_id, agent_id,
                )
                summary = None
            if summary is None:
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
        # Issue #180: the full result is the ``data`` the simulator surfaces in
        # its execute result payload; return it for command_results parity.
        # Issue #418: handler-produced results (even error-keyed ones) carry
        # the "execute" label; only dispatch denials read as "error".
        return "execute", result

    def _do_open_app(self, cmd: dict, agent_id: str) -> Optional[dict]:
        # Issue #211: same shared target resolution as the simulator, so a
        # command whose target arrives in `_raw` opens the same tab on both paths.
        # Issue #207: coerce falsy/non-string ids before they reach open_app,
        # where _is_system_app would raise AttributeError and abort the turn.
        app_id = coerce_app_id(target_from_raw(cmd, "app_id"))
        if app_id is None:
            err = app_not_found_error(None)
            if self.past_actions_svc is not None:
                self.past_actions_svc.record_action(
                    agent_id, "assistant", json.dumps(err),
                    time_svc=self.time_svc,
                )
            return err
        params = cmd.get("params")
        tab_label = cmd.get("tab_label")
        # Issue #485: share the simulator's label coercion so a non-string
        # cannot reach the SQLite bind in open_app (both paths catch only
        # ValueError there). A coerced "" opens with an empty label.
        tab_label = coerce_tab_label(tab_label)
        # Every tab gets a label: app handlers only persist their execute
        # results into the tab when the execute carries a tab_label, so an
        # unlabeled open left the tab at "Not executed yet" forever and the
        # model had to guess from a one-line summary (observed: code_grep
        # match files never reached the prompt). Unique per app so
        # _update_tabs matching stays deterministic.
        if not tab_label:
            open_tabs = [t for t in self.app_tab_mgr.list_open_apps(agent_id)
                         if t.app_id == app_id]
            taken = {t.tab_label for t in open_tabs}
            tab_label = app_id
            n = 2
            while tab_label in taken:
                tab_label = f"{app_id}-{n}"
                n += 1
        # Issue #146: model-supplied open params are untrusted exactly like the
        # execute action dict hardened in #107. Strip harness-owned keys, then
        # stamp the TRUSTED acting agent_id so a forged agent_id / _app_config
        # cannot reach open_app, tab persistence or generate_interface (this
        # also covers issue #144's __note__ owner scoping).
        params = strip_reserved_action_keys(params) if isinstance(params, dict) else {}
        params["agent_id"] = agent_id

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
                    time_svc=self.time_svc,
                )
            logger.info("Agent %s opened app '%s' (tab %s)", agent_id, app_id, tab_id)
            # Issue #180/#229: same ``data`` shape as the simulator's open result.
            return open_result(tab_id, app_id, interface)
        except ValueError as e:
            logger.warning("Agent %s failed to open app '%s': %s", agent_id, app_id, e)
            # Issue #229: the simulator pre-checks the registry and reports the
            # shorter bounded error; normalize that one case so both in-turn
            # channels surface the identical payload. Other ValueErrors (e.g.
            # install/enable policy) already carry the same message on both.
            err = (app_not_found_error(app_id)
                   if str(e) == f"App '{app_id}' not found in registry"
                   else error_result(str(e)))
            if self.past_actions_svc is not None:
                self.past_actions_svc.record_action(
                    agent_id, "assistant",
                    json.dumps(err),
                    time_svc=self.time_svc,
                )
            # Issue #229: the simulator emits a truthy {"error": ...} dict for
            # this failure, which dispatch surfaces as a normal result. Return
            # it here too so the production in-turn channel is not silent.
            return err

    def _do_hide_tab(self, cmd: dict, agent_id: str, hidden: bool) -> Optional[dict]:
        """Operator screen cleanup: hide/unhide a tab without closing it."""
        tab_id = target_from_raw(cmd, "tab_id")
        verb = "hide" if hidden else "unhide"
        if not tab_id:
            logger.warning("Agent %s sent %s_tab without tab_id", agent_id, verb)
            err = error_result("tab_id required")
            if self.past_actions_svc is not None:
                self.past_actions_svc.record_action(
                    agent_id, "assistant", json.dumps(err), time_svc=self.time_svc,
                )
            return err
        if self.app_tab_mgr.set_tab_hidden(tab_id, hidden, agent_id=agent_id):
            if self.past_actions_svc is not None:
                self.past_actions_svc.record_action(
                    agent_id, "assistant",
                    json.dumps(hide_result(tab_id, hidden)),
                    time_svc=self.time_svc,
                )
            logger.info("Agent %s %sd tab %s", agent_id, verb, tab_id)
            return hide_result(tab_id, hidden)
        logger.warning("Agent %s failed to %s tab %s: not found", agent_id, verb, tab_id)
        err = error_result(f"Tab '{tab_id}' not found")
        if self.past_actions_svc is not None:
            self.past_actions_svc.record_action(
                agent_id, "assistant", json.dumps(err), time_svc=self.time_svc,
            )
        return err

    def _do_close_tab(self, cmd: dict, agent_id: str) -> Optional[dict]:
        # Issue #211: mirror the simulator's `_raw` fallback for the tab id.
        tab_id = target_from_raw(cmd, "tab_id")
        if not tab_id:
            logger.warning("Agent %s sent close_tab without tab_id", agent_id)
            err = error_result("tab_id required")
            if self.past_actions_svc is not None:
                self.past_actions_svc.record_action(
                    agent_id, "assistant",
                    json.dumps(err),
                    time_svc=self.time_svc,
                )
            return err
        try:
            closed = self.app_tab_mgr.close_tab(tab_id, agent_id=agent_id)
            if closed:
                if self.past_actions_svc is not None:
                    self.past_actions_svc.record_action(
                        agent_id, "assistant",
                        json.dumps({"tab_id": tab_id, "status": "closed"}),
                        time_svc=self.time_svc,
                    )
                logger.info("Agent %s closed tab %s", agent_id, tab_id)
                # Issue #180/#229: same ``data`` shape as the simulator's close result.
                return close_result(tab_id)
            else:
                logger.warning("Agent %s failed to close tab %s: not found", agent_id, tab_id)
                err = error_result(f"Tab '{tab_id}' not found")
                if self.past_actions_svc is not None:
                    self.past_actions_svc.record_action(
                        agent_id, "assistant",
                        json.dumps(err),
                        time_svc=self.time_svc,
                    )
                return err
        except ValueError as e:
            logger.warning("Agent %s failed to close tab %s: %s", agent_id, tab_id, e)
            err = error_result(str(e))
            if self.past_actions_svc is not None:
                self.past_actions_svc.record_action(
                    agent_id, "assistant",
                    json.dumps(err),
                    time_svc=self.time_svc,
                )
            return err
