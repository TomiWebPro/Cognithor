"""Detect tab hide/unhide oscillation inside a run loop (Q34).

Under a tight context budget a model can hide a tab, reveal it and hide it
again without ever doing work. Every turn differs from the one before, so the
exact-repeat and same-target guards never fire and the run burns its turns.
This guard watches the *visibility state* instead: a turn "reverses" when it
puts a tab back into a state it had already left.
"""

from __future__ import annotations

from collections import deque

# Look-back in turns, and how many of them may be reversals. A plain
# hide/unhide/hide/... loop is hinted on its 3rd turn and stopped on its 5th,
# the same turn on which the exact-repeat guard stops an identical command.
WINDOW_TURNS = 8
HINT_AT_REVERSALS = 2
STALL_AT_REVERSALS = 4

TOGGLE_HINT_TEXT = (
    "Tabs hidden and shown back and forth: leave them as they are and "
    "do the next task step"
)

_TOGGLE_COMMANDS = frozenset({"hide", "unhide"})
# Looking around or failing is not progress, so it does not clear the streak.
_IDLE_COMMANDS = frozenset({"context", "tabs", "apps", "help", "error"})


class TabToggleGuard:
    """Counts reversing turns in the current streak of toggle-only turns.

    Any turn that does real work (execute, open, note, diary, wait, ...) clears
    the streak: hiding a tab, working, and restoring it is normal screen
    management. Hiding or restoring many tabs in one turn counts once.
    """

    def __init__(self) -> None:
        self._last_state: dict[str, str] = {}
        self._reversals: deque[bool] = deque(maxlen=WINDOW_TURNS)

    def observe(self, command_results: list[dict] | None) -> int:
        """Record one turn; return the reversing turns inside the window."""
        entries = [e for e in command_results or [] if isinstance(e, dict)]
        if any(e.get("command") not in _TOGGLE_COMMANDS | _IDLE_COMMANDS for e in entries):
            self._last_state.clear()
            self._reversals.clear()
            return 0

        # Only the net state per turn matters; failed toggles change nothing.
        state: dict[str, str] = {}
        for entry in entries:
            data = entry.get("data")
            if entry.get("command") in _TOGGLE_COMMANDS and isinstance(data, dict):
                if data.get("tab_id") and data.get("status"):
                    state[str(data["tab_id"])] = str(data["status"])
        self._reversals.append(any(
            self._last_state.get(tab_id, status) != status
            for tab_id, status in state.items()
        ))
        self._last_state.update(state)
        return sum(self._reversals)
