from __future__ import annotations

import datetime
import logging
import string
from typing import TYPE_CHECKING, Iterable, Optional

from secure_db_service import SecureDbService

if TYPE_CHECKING:
    from core.time.time_service import TimeService

logger = logging.getLogger(__name__)

# Issue #204: the fresh "ringing" banner is prepended to every turn's prompt
# and saved context, so it must be as bounded as the __time__ tab's pending
# list (issue #114). Both live here so the two surfaces cannot drift apart.
ALARM_NOTICE_CAP = 10
ALARM_MSG_CAP = 80
MAX_ALARM_MESSAGE_CHARS = 500


def normalize_alarm_message(value) -> str:
    """Coerce and bound an alarm message before storing or returning it."""
    message = value if isinstance(value, str) else str(value or "")
    return message[:MAX_ALARM_MESSAGE_CHARS]


def _generate_alarm_id() -> str:
    import secrets
    chars = string.ascii_lowercase + string.digits
    # Issue #145: crypto-random ids (were random.choices — guessable).
    return ''.join(secrets.choice(chars) for _ in range(8))


def build_alarm_notification(
    fresh: list[dict],
    previous: list[dict] | list[str],
    previous_count: Optional[int] = None,
) -> str:
    """Build the ``[Alarm Ringing!]`` context decoration (issues #076/#116).

    Single source of truth shared by the production ``AgentRunner`` and the
    simulator context path so the two cannot drift (agent.md: "the simulator
    is the contract"). Only *freshly* fired alarms get the full multi-line
    banner; previously-triggered-but-unacknowledged alarms get one bounded
    reminder line so a rebuilt context is not spammed on every turn.

    Issue #215: ``previous`` is normally a bounded list of *ids* plus an exact
    ``previous_count`` for the "+N more" figure, so the reminder no longer
    needs every triggered row materialized on every turn. The legacy list of
    dicts is still accepted for direct callers.
    """
    if fresh:
        alarm_lines = ["[Alarm Ringing!]"]
        for a in fresh[:ALARM_NOTICE_CAP]:
            msg = a.get("message", "") or "(no message)"
            if len(msg) > ALARM_MSG_CAP:
                msg = msg[:ALARM_MSG_CAP] + "…"
            alarm_lines.append(f"  {msg} (id={a['id']})")
        hidden = len(fresh) - min(len(fresh), ALARM_NOTICE_CAP)
        if hidden > 0:
            alarm_lines.append(f"  ... ({hidden} more alarms firing)")
        alarm_lines.append('  Acknowledge: {"command": "acknowledge_alarm", "alarm_id": "..."}')
        alarm_lines.append("")
        return "\n".join(alarm_lines)
    if previous:
        ids = [p if isinstance(p, str) else p["id"] for p in previous]
        total = previous_count if previous_count is not None else len(ids)
        shown = ", ".join(ids[:3])
        more = f" (+{total - 3} more)" if total > 3 else ""
        return (
            f"[Alarms awaiting acknowledgement: {shown}{more}] "
            '— acknowledge with {"command":"acknowledge_alarm","alarm_id":"..."}'
        )
    return ""


def collect_alarm_notification(alarm_svc, agent_id: str, only_ids=None) -> str:
    """Fire due alarms and return the context notification for ``agent_id``.

    ``check_alarms`` is authoritative: it marks newly-due alarms triggered.
    Anything already triggered but unacknowledged becomes the compact reminder
    (never re-banner the same alarm on every context rebuild). Returns "" when
    there is no alarm service or nothing to report (issue #116).

    ``only_ids`` scopes the firing to a snapshot of alarm ids (issue #289):
    the simulator collects lazily on the first emitted context, but alarms
    *created* mid-dispatch must not fire in the same dispatch — production
    collects once at turn start and fires those on the next turn. ``None``
    (the production call shape) fires everything due.
    """
    notification, _fresh_ids = collect_alarm_notification_with_ids(alarm_svc, agent_id)
    return notification


def collect_alarm_notification_with_ids(alarm_svc, agent_id: str, only_ids=None) -> tuple[str, set[str]]:
    """Like :func:`collect_alarm_notification` but also returns fresh ids.

    Issue #248: the ids fired at turn start are needed to re-render the banner
    after in-turn commands (an ``acknowledge_alarm`` deletes the row, so a
    later rebuild must not re-prepend the stale pre-captured string).
    """
    if alarm_svc is None:
        return "", set()
    fresh = alarm_svc.check_alarms(agent_id, only_ids=only_ids)
    fresh_ids = {a["id"] for a in fresh}
    previous_ids = alarm_svc.get_triggered_alarm_ids(
        agent_id, limit=3, exclude_ids=fresh_ids
    )
    previous_count = alarm_svc.count_triggered_alarms(
        agent_id, exclude_ids=fresh_ids
    )
    return build_alarm_notification(fresh, previous_ids, previous_count=previous_count), fresh_ids


def render_alarm_notification(alarm_svc, agent_id: str, fresh_ids=()) -> str:
    """Re-render the banner from current DB state without firing (issue #248).

    Never calls ``check_alarms``: ids in ``fresh_ids`` that are still triggered
    keep the full ringing banner; acknowledged ids vanished from the triggered
    set, so their banner becomes empty. All other triggered ids render as the
    compact reminder, exactly like the first snapshot.
    """
    if alarm_svc is None:
        return ""
    keep = {str(i) for i in fresh_ids}
    triggered = alarm_svc.get_triggered_alarms(agent_id)
    by_id = {a["id"]: a for a in triggered}
    fresh = [by_id[i] for i in keep if i in by_id]
    previous_ids = alarm_svc.get_triggered_alarm_ids(
        agent_id, limit=3, exclude_ids=keep
    )
    previous_count = alarm_svc.count_triggered_alarms(
        agent_id, exclude_ids=keep
    )
    return build_alarm_notification(fresh, previous_ids, previous_count=previous_count)


class AlarmService:
    def __init__(self, svc: SecureDbService, time_svc: TimeService):
        self._svc = svc
        self._time_svc = time_svc
        self._init_db()

    def _init_db(self) -> None:
        self._svc.execute_script_once('alarms', """
            CREATE TABLE IF NOT EXISTS agent_alarms (
                id            TEXT PRIMARY KEY,
                agent_id      TEXT NOT NULL,
                alarm_time    TEXT NOT NULL,
                time_type     TEXT DEFAULT 'agent',
                message       TEXT DEFAULT '',
                triggered     INTEGER DEFAULT 0,
                scheduler_woken INTEGER DEFAULT 0,
                created_at    TEXT DEFAULT (datetime('now'))
            );
            CREATE INDEX IF NOT EXISTS idx_agent_alarms_agent
                ON agent_alarms(agent_id, triggered);
        """)
        # Issue #301: the scheduler's wake marker must exist on databases
        # created before the column was added. ADD COLUMN is idempotent here
        # via the duplicate-column guard — a failed migration must never
        # break service construction.
        try:
            self._svc.execute(
                "ALTER TABLE agent_alarms ADD COLUMN scheduler_woken INTEGER DEFAULT 0")
        except Exception:
            pass

    def set_alarm(
        self,
        agent_id: str,
        alarm_time: str,
        time_type: str = "agent",
        message: str = "",
    ) -> Optional[str]:
        # Issue #310: bound the message at the authoritative layer so every
        # writer (dispatch, simulator, REST, app accessor) is capped alike.
        message = normalize_alarm_message(message)
        if time_type not in ("agent", "real"):
            time_type = "agent"
        now = self._time_svc.now()
        alarm_dt = datetime.datetime.fromisoformat(alarm_time)

        if time_type == "real":
            real_now = datetime.datetime.now(datetime.timezone.utc)
            if alarm_dt.tzinfo is None:
                alarm_dt = alarm_dt.replace(tzinfo=datetime.timezone.utc)
            elapsed = (alarm_dt - real_now).total_seconds()
            ratio = self._time_svc.get_ratio()
            agent_offset = elapsed * ratio
            converted = now + datetime.timedelta(seconds=agent_offset)
            alarm_time = converted.isoformat()
        else:
            aware_input = alarm_dt.tzinfo is not None
            if not aware_input:
                alarm_dt = alarm_dt.replace(tzinfo=now.tzinfo or datetime.timezone.utc)
            if alarm_dt <= now:
                logger.warning("Alarm time %s is in the past (agent time %s)", alarm_dt, now)
                return None
            if aware_input:
                # Issue #499: persist the instant in UTC. The due test in
                # check_alarms (and the scheduler's) is a TEXT compare against
                # now().isoformat() (+00:00); storing the raw offset string
                # compares offsets lexicographically and fires hours
                # early/late. Naive input keeps its legacy raw storage.
                alarm_time = alarm_dt.astimezone(datetime.timezone.utc).isoformat()

        alarm_id = _generate_alarm_id()
        now_str = datetime.datetime.now(datetime.timezone.utc).isoformat()
        self._svc.execute(
            """INSERT INTO agent_alarms (id, agent_id, alarm_time, time_type, message, triggered, created_at)
             VALUES (?, ?, ?, ?, ?, 0, ?)""",
            (alarm_id, agent_id, alarm_time, time_type, message, now_str),
        )
        return alarm_id

    def check_alarms(self, agent_id: str, only_ids=None) -> list[dict]:
        now = self._time_svc.now().isoformat()
        # Issue #289: ``only_ids`` scopes the firing to alarms that existed
        # when the dispatch started, so a lazily-collected simulator context
        # cannot fire an alarm another command in the same batch just created
        # (production fires those on the next turn). ``None`` keeps the
        # unscoped production shape; an empty snapshot fires nothing.
        if only_ids is None:
            rows = self._svc.query(
                """SELECT * FROM agent_alarms
                 WHERE agent_id = ? AND triggered = 0 AND alarm_time <= ?
                 ORDER BY alarm_time ASC""",
                (agent_id, now),
            )
        elif not only_ids:
            return []
        else:
            scope = [str(i) for i in only_ids]
            ph = ",".join("?" for _ in scope)
            rows = self._svc.query(
                f"""SELECT * FROM agent_alarms
                 WHERE agent_id = ? AND triggered = 0 AND alarm_time <= ?
                 AND id IN ({ph})
                 ORDER BY alarm_time ASC""",
                (agent_id, now, *scope),
            )
        results = []
        for r in rows:
            self._svc.execute(
                "UPDATE agent_alarms SET triggered = 1 WHERE id = ?",
                (r["id"],),
            )
            results.append({
                "id": r["id"],
                "agent_id": r["agent_id"],
                "alarm_time": r["alarm_time"],
                "time_type": r["time_type"],
                "message": r["message"] or "",
            })
        return results

    def check_tagged_alarms(self, agent_id: str, tag_prefix: str) -> list[dict]:
        """Fire only due alarms whose message starts with ``tag_prefix``.

        Issue #324: the reminder app's ``check`` used the agent-wide
        ``check_alarms``, flipping ``triggered = 1`` for every due alarm of
        the agent — including other apps' and bare alarms — while reporting
        only its own. Those consumed alarms then rendered as bare-id compact
        reminders with no message and no acknowledge path. Scoping the firing
        UPDATE to the tag leaves foreign alarms fresh for their own path.
        """
        now = self._time_svc.now().isoformat()
        escaped = (str(tag_prefix).replace("\\", "\\\\")
                   .replace("%", "\\%").replace("_", "\\_") + "%")
        rows = self._svc.query(
            """SELECT * FROM agent_alarms
             WHERE agent_id = ? AND triggered = 0 AND alarm_time <= ?
             AND message LIKE ? ESCAPE '\\'
             ORDER BY alarm_time ASC""",
            (agent_id, now, escaped),
        )
        results = []
        for r in rows:
            self._svc.execute(
                "UPDATE agent_alarms SET triggered = 1 WHERE id = ?",
                (r["id"],),
            )
            results.append({
                "id": r["id"],
                "agent_id": r["agent_id"],
                "alarm_time": r["alarm_time"],
                "time_type": r["time_type"],
                "message": r["message"] or "",
            })
        return results

    # Issue #145: both destructive accessors take an optional agent_id. When
    # given, the existence check AND the DELETE are scoped with
    # AND agent_id = ? so one agent can never clear another agent's alarms.
    # Callers must pass the TRUSTED acting agent_id, never model-supplied.
    def acknowledge_alarm(self, alarm_id: str, agent_id: Optional[str] = None) -> bool:
        if agent_id is None:
            existing = self._svc.query_one(
                "SELECT id FROM agent_alarms WHERE id = ?", (alarm_id,)
            )
        else:
            existing = self._svc.query_one(
                "SELECT id FROM agent_alarms WHERE id = ? AND agent_id = ?",
                (alarm_id, agent_id),
            )
        if existing is None:
            return False
        if agent_id is None:
            self._svc.execute("DELETE FROM agent_alarms WHERE id = ?", (alarm_id,))
        else:
            self._svc.execute(
                "DELETE FROM agent_alarms WHERE id = ? AND agent_id = ?",
                (alarm_id, agent_id),
            )
        return True

    def get_triggered_alarms(self, agent_id: str) -> list[dict]:
        rows = self._svc.query(
            """SELECT * FROM agent_alarms
             WHERE agent_id = ? AND triggered = 1
             ORDER BY alarm_time ASC""",
            (agent_id,),
        )
        return [
            {
                "id": r["id"],
                "agent_id": r["agent_id"],
                "alarm_time": r["alarm_time"],
                "time_type": r["time_type"],
                "message": r["message"] or "",
            }
            for r in rows
        ]

    def get_triggered_alarm_ids(
        self,
        agent_id: str,
        limit: int = 3,
        exclude_ids: Iterable[str] = (),
    ) -> list[str]:
        """Bounded id-only query behind the compact reminder (issue #215).

        Exclusions are applied in SQL *before* the LIMIT so freshly-fired
        alarms do not consume any of the three display slots. Only ids are
        selected — never the up-to-500-char message or the other row fields.
        """
        exclude = [str(i) for i in exclude_ids]
        if exclude:
            placeholders = ",".join("?" for _ in exclude)
            sql = (
                "SELECT id FROM agent_alarms "
                "WHERE agent_id = ? AND triggered = 1 "
                f"AND id NOT IN ({placeholders}) "
                "ORDER BY alarm_time ASC LIMIT ?"
            )
            params = (agent_id, *exclude, limit)
        else:
            sql = (
                "SELECT id FROM agent_alarms "
                "WHERE agent_id = ? AND triggered = 1 "
                "ORDER BY alarm_time ASC LIMIT ?"
            )
            params = (agent_id, limit)
        return [r["id"] for r in self._svc.query(sql, params)]

    def count_triggered_alarms(
        self, agent_id: str, exclude_ids: Iterable[str] = ()
    ) -> int:
        """Cheap exact COUNT for the reminder's "+N more" (issue #215)."""
        exclude = [str(i) for i in exclude_ids]
        if exclude:
            placeholders = ",".join("?" for _ in exclude)
            sql = (
                "SELECT COUNT(*) AS n FROM agent_alarms "
                "WHERE agent_id = ? AND triggered = 1 "
                f"AND id NOT IN ({placeholders})"
            )
            params = (agent_id, *exclude)
        else:
            sql = (
                "SELECT COUNT(*) AS n FROM agent_alarms "
                "WHERE agent_id = ? AND triggered = 1"
            )
            params = (agent_id,)
        row = self._svc.query_one(sql, params)
        return int(row["n"]) if row else 0

    def count_pending_alarms(self, agent_id: str) -> int:
        """Cheap COUNT for the always-on time tab (issue #114).

        Lets the renderer report an exact "N more" without materializing the
        full pending row set on every context rebuild.
        """
        row = self._svc.query_one(
            "SELECT COUNT(*) AS n FROM agent_alarms WHERE agent_id = ? AND triggered = 0",
            (agent_id,),
        )
        return int(row["n"]) if row else 0

    def get_pending_alarms(
        self, agent_id: str, limit: Optional[int] = None
    ) -> list[dict]:
        """Return pending alarms, optionally bounded by ``limit`` (issue #114).

        Default (no limit) is unchanged for callers that need the full list;
        the time tab passes a small cap so a large alarm set is not fetched
        just to be truncated for display.
        """
        sql = """SELECT * FROM agent_alarms
             WHERE agent_id = ? AND triggered = 0
             ORDER BY alarm_time ASC"""
        params: list | tuple = (agent_id,)
        if limit is not None:
            sql += " LIMIT ?"
            params = (agent_id, limit)
        rows = self._svc.query(sql, params)
        return [
            {
                "id": r["id"],
                "agent_id": r["agent_id"],
                "alarm_time": r["alarm_time"],
                "time_type": r["time_type"],
                "message": r["message"] or "",
            }
            for r in rows
        ]

    def list_alarms(self, agent_id: str) -> list[dict]:
        rows = self._svc.query(
            "SELECT * FROM agent_alarms WHERE agent_id = ? ORDER BY created_at DESC",
            (agent_id,),
        )
        return [
            {
                "id": r["id"],
                "agent_id": r["agent_id"],
                "alarm_time": r["alarm_time"],
                "time_type": r["time_type"],
                "message": r["message"] or "",
                "triggered": bool(r["triggered"]),
                "created_at": r["created_at"],
            }
            for r in rows
        ]

    def batch_list_alarms(self, agent_ids: list[str]) -> dict[str, list[dict]]:
        if not agent_ids:
            return {}
        placeholders = ",".join("?" for _ in agent_ids)
        rows = self._svc.query(
            f"SELECT * FROM agent_alarms WHERE agent_id IN ({placeholders}) ORDER BY created_at DESC",
            agent_ids,
        )
        grouped: dict[str, list[dict]] = {aid: [] for aid in agent_ids}
        for r in rows:
            aid = r["agent_id"]
            if aid in grouped:
                grouped[aid].append({
                    "id": r["id"],
                    "agent_id": r["agent_id"],
                    "alarm_time": r["alarm_time"],
                    "time_type": r["time_type"],
                    "message": r["message"] or "",
                    "triggered": bool(r["triggered"]),
                    "created_at": r["created_at"],
                })
        return grouped

    def cancel_alarm(self, alarm_id: str, agent_id: Optional[str] = None) -> bool:
        if agent_id is None:
            existing = self._svc.query_one(
                "SELECT id FROM agent_alarms WHERE id = ? AND triggered = 0",
                (alarm_id,),
            )
        else:
            # Issue #145: owner-scoped (see acknowledge_alarm above).
            existing = self._svc.query_one(
                "SELECT id FROM agent_alarms WHERE id = ? AND agent_id = ? AND triggered = 0",
                (alarm_id, agent_id),
            )
        if existing is None:
            return False
        if agent_id is None:
            self._svc.execute("DELETE FROM agent_alarms WHERE id = ?", (alarm_id,))
        else:
            self._svc.execute(
                "DELETE FROM agent_alarms WHERE id = ? AND agent_id = ?",
                (alarm_id, agent_id),
            )
        return True
