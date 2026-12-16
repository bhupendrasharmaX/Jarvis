"""Profile-local reminders and bounded, read-only scheduled diagnostics."""

from datetime import UTC, datetime
from threading import Event
from time import time
from typing import Literal
from uuid import uuid4

from pydantic import Field
from sqlalchemy import text

from security.private_text import sensitive
from tools.registry import Action, Arguments, Cancelled, Permission, Tool, ToolError

PERIOD = {"once": 0, "daily": 86400, "weekly": 604800}
DIAGNOSTICS = ("system.info", "apps.list")


class When(Arguments):
    due: str = Field(min_length=10, max_length=40)
    repeat: Literal["once", "daily", "weekly"] = "once"


class Reminder(When):
    message: str = Field(min_length=1, max_length=300)


class ScheduledTool(When):
    tool: Literal["system.info", "apps.list"]


class Selected(Arguments):
    id: str = Field(pattern=r"^[a-f0-9]{32}$")


def timestamp(value):
    try:
        when = datetime.fromisoformat(value)
        if when.utcoffset() is not None and 1970 <= when.year <= 9998:
            return int(when.timestamp())
    except (ValueError, OverflowError, OSError):
        pass
    raise ToolError("Enter an ISO date and time with a UTC offset.")


def display_time(value):
    return datetime.fromtimestamp(value, UTC).isoformat(timespec="seconds")


class LocalSchedules:
    def __init__(self, db):
        self.db = db
        with db.session() as s:
            s.execute(
                text("""CREATE TABLE IF NOT EXISTS local_schedules(
                id TEXT PRIMARY KEY, action TEXT NOT NULL, label TEXT NOT NULL,
                due INTEGER NOT NULL,
                period INTEGER NOT NULL, state TEXT NOT NULL, lease TEXT, lease_until INTEGER)""")
            )
            s.execute(
                text("""CREATE TABLE IF NOT EXISTS schedule_receipts(
                id TEXT NOT NULL REFERENCES local_schedules(id) ON DELETE CASCADE,
                due INTEGER NOT NULL, finished INTEGER NOT NULL, result TEXT NOT NULL,
                PRIMARY KEY(id,due))""")
            )

    def catalog(self):
        return (
            Tool(
                "reminders.create",
                "Create a local desktop reminder.",
                Reminder,
                Permission.APPROVAL,
                self.prepare,
            ),
            Tool(
                "schedules.create",
                "Schedule a local read-only diagnostic.",
                ScheduledTool,
                Permission.APPROVAL,
                self.prepare,
            ),
            Tool(
                "schedules.list",
                "List local reminders and diagnostic schedules.",
                Arguments,
                Permission.SAFE,
                lambda p, r, s: Action({}, self.listing),
            ),
            Tool(
                "schedules.history",
                "Read recent local notifications and results.",
                Arguments,
                Permission.SAFE,
                lambda p, r, s: Action({}, self.history),
            ),
            Tool(
                "schedules.remove",
                "Remove a schedule and its notification history.",
                Selected,
                Permission.APPROVAL,
                self.prepare_remove,
            ),
        )

    def prepare(self, params, run, stack):
        due = timestamp(params.due)
        reminder = isinstance(params, Reminder)
        action = "reminder" if reminder else params.tool
        label = params.message.strip() if reminder else action
        if not label or sensitive(label):
            raise ToolError("Use a reminder message without credentials.")
        identifier = uuid4().hex

        def save():
            with self.db.session() as s:
                s.execute(
                    text("""INSERT INTO local_schedules(id,action,label,due,period,state)
                    VALUES (:id,:action,:label,:due,:period,'active')"""),
                    dict(
                        id=identifier,
                        action=action,
                        label=label,
                        due=due,
                        period=PERIOD[params.repeat],
                    ),
                )
            return {"id": identifier, "due": display_time(due)}

        return Action(
            {"action": action, "label": label, "due": display_time(due), "repeat": params.repeat},
            save,
        )

    def prepare_remove(self, params, run, stack):
        with self.db.session() as s:
            row = (
                s.execute(
                    text("SELECT id,label FROM local_schedules WHERE id=:id"), {"id": params.id}
                )
                .mappings()
                .first()
            )
        if row is None:
            raise ToolError("Schedule unavailable.")

        def remove():
            with self.db.session() as s:
                count = s.execute(
                    text("DELETE FROM local_schedules WHERE id=:id"), {"id": params.id}
                ).rowcount
            if count != 1:
                raise ToolError("Schedule already removed.")
            return {"removed": params.id}

        return Action(dict(row), remove)

    def listing(self):
        with self.db.session() as s:
            rows = s.execute(
                text("""SELECT id,action,label,due,period,state FROM local_schedules
                ORDER BY state,due,id""")
            ).mappings()
            return [dict(row) | {"due": display_time(row["due"])} for row in rows]

    def history(self):
        with self.db.session() as s:
            rows = s.execute(
                text("""SELECT id,due,finished,result FROM schedule_receipts
                ORDER BY finished DESC,rowid DESC LIMIT 100""")
            ).mappings()
            return [
                dict(row)
                | {"due": display_time(row["due"]), "finished": display_time(row["finished"])}
                for row in rows
            ]

    def tick(self, registry, stop: Event):
        """Claim one occurrence across desktop instances; a crashed reader may run again."""
        if stop.is_set():
            return None
        now = int(time())
        due = """SELECT id FROM local_schedules WHERE state='active' AND due<=:now
            AND (lease IS NULL OR lease_until<=:now) ORDER BY due,id LIMIT 1"""
        # Finish the read transaction before attempting to claim work under WAL.
        with self.db.session() as s:
            candidate = s.scalar(text(due), {"now": now})
        if candidate is None or stop.is_set():
            return None
        token = uuid4().hex
        with self.db.session() as s:
            job = (
                s.execute(
                    text(f"""UPDATE local_schedules SET lease=:lease,lease_until=:until
                WHERE id=({due})
                RETURNING id,action,label,due,period"""),
                    {"now": now, "lease": token, "until": now + 120},
                )
                .mappings()
                .first()
            )
        if not job:
            return None
        action = job["action"]
        try:
            if action == "reminder":
                result = job["label"]
            elif action in DIAGNOSTICS:
                if registry.catalog()[action]["permission"] != Permission.SAFE:
                    raise ToolError("Scheduled capability changed.")
                value = registry.dispatch(action, {}, stop)
                if action == "system.info":
                    result = f"{value['system']} {value['release']} ({value['machine']})"
                else:
                    result = "Available applications: " + (", ".join(value) or "none")
            else:
                raise ToolError("Unsupported scheduled action.")
        except Cancelled:
            with self.db.session() as s:
                s.execute(
                    text("""UPDATE local_schedules SET lease=NULL,lease_until=NULL
                    WHERE id=:id AND lease=:lease"""),
                    {"id": job["id"], "lease": token},
                )
            return None
        except (ToolError, TypeError, KeyError):
            result = "Scheduled diagnostic failed. Review the automation audit."
        finished = int(time())
        period = job["period"]
        following = job["due"]
        if period:
            following += (max(0, finished - following) // period + 1) * period
        with self.db.session() as s:
            updated = s.execute(
                text("""UPDATE local_schedules SET due=:due,state=:state,
                lease=NULL,lease_until=NULL WHERE id=:id AND lease=:lease"""),
                {
                    "id": job["id"],
                    "lease": token,
                    "due": following,
                    "state": "active" if period else "finished",
                },
            )
            if updated.rowcount != 1:
                return None
            s.execute(
                text("""INSERT INTO schedule_receipts VALUES (:id,:due,:finished,:result)"""),
                {"id": job["id"], "due": job["due"], "finished": finished, "result": result},
            )
        return result
