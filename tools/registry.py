"""Single dispatch boundary for trusted, statically registered computer actions."""

from collections.abc import Callable
from contextlib import ExitStack
from dataclasses import dataclass
from enum import StrEnum
from threading import Event
from time import monotonic
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, ValidationError
from sqlalchemy import text

from database.store import Database


class ToolError(RuntimeError):
    """Safe diagnostic for display to the user."""

    event = "failed"


class Denied(ToolError):
    event = "denied"


class Cancelled(ToolError):
    event = "cancelled"


class Expired(ToolError):
    event = "expired"


class ResourceBusy(ToolError):
    """A Windows resource was temporarily locked."""


class Permission(StrEnum):
    SAFE = "SAFE"
    APPROVAL = "APPROVAL REQUIRED"
    RESTRICTED = "RESTRICTED"


class Arguments(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)


@dataclass(frozen=True)
class Run:
    cancel: Event
    deadline: float
    validate_scope: Callable[[], None] | None = None

    def check(self) -> None:
        if self.cancel.is_set():
            raise Cancelled("Cancelled.")
        if monotonic() >= self.deadline:
            raise Expired("Request expired.")
        if self.validate_scope:
            self.validate_scope()


@dataclass(frozen=True)
class Action:
    preview: dict
    execute: Callable


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    schema: type[Arguments]
    permission: Permission
    prepare: Callable
    timeout: int = 60


class Registry:
    def __init__(
        self, db: Database, catalog: tuple[Tool, ...], approve: Callable, policy: Callable[[], None]
    ):
        self.db = db
        self._tools = {tool.name: tool for tool in catalog}
        if len(self._tools) != len(catalog):
            raise ValueError("Tool names must be unique.")
        self._approve = approve
        self._policy = policy
        with db.session() as s:
            s.execute(
                text("""CREATE TABLE IF NOT EXISTS tool_audit (
                id INTEGER PRIMARY KEY, request TEXT NOT NULL, tool TEXT NOT NULL,
                event TEXT NOT NULL, utc TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""")
            )

    def catalog(self) -> dict:
        return {
            t.name: {
                "description": t.description,
                "permission": t.permission.value,
                "schema": t.schema.model_json_schema(),
                "timeout_seconds": t.timeout,
            }
            for t in self._tools.values()
        }

    def _audit(self, request: str, name: str, event: str) -> None:
        try:
            with self.db.session() as s:
                s.execute(
                    text("INSERT INTO tool_audit(request,tool,event) VALUES (:id,:tool,:event)"),
                    {"id": request, "tool": name, "event": event},
                )
        except Exception:
            raise ToolError("Unable to write the automation audit record.") from None

    def history(self, limit: int = 100) -> list[dict]:
        """Return recent audit events, newest first, including prior sessions."""
        if type(limit) is not int or not 1 <= limit <= 500:
            raise ValueError("Choose a history limit between 1 and 500.")
        try:
            with self.db.session() as session:
                rows = session.execute(
                    text("SELECT request,tool,event,utc FROM tool_audit ORDER BY id DESC LIMIT :n"),
                    {"n": limit},
                )
                return [dict(row) for row in rows.mappings()]
        except Exception:
            raise ToolError("Automation audit history is unavailable.") from None

    def dispatch(self, name: str, arguments: dict, cancel: Event, *, parent: Run | None = None):
        started = monotonic()
        request = str(uuid4())
        tool = self._tools.get(name) if isinstance(name, str) else None
        label = tool.name if tool else "unknown"
        self._audit(request, label, "requested")
        try:
            if not tool or tool.permission == Permission.RESTRICTED:
                raise Denied("Tool is restricted or unavailable.")
            self._policy()
            params = tool.schema.model_validate(arguments)
            deadline = started + tool.timeout
            run = Run(
                cancel,
                min(deadline, parent.deadline) if parent else deadline,
                parent.validate_scope if parent else None,
            )
            run.check()
            with ExitStack() as resources:
                action = tool.prepare(params, run, resources)
                run.check()
                if tool.permission == Permission.APPROVAL:
                    allowed = self._approve(tool, action.preview, run)
                    run.check()
                    if allowed is not True:
                        raise Denied("Approval denied.")
                    self._audit(request, label, "approved")
                self._audit(request, label, "dispatching")
                self._policy()
                run.check()
                result = action.execute()
        except ValidationError:
            self._audit(request, label, "invalid")
            raise ToolError("Invalid arguments for this tool.") from None
        except ToolError as error:
            self._audit(request, label, error.event)
            raise
        except ImportError:
            self._audit(request, label, "unavailable")
            raise ToolError("Install the current desktop extra to enable Windows tools.") from None
        except Exception as error:
            self._audit(request, label, "failed")
            if getattr(error, "winerror", None) in (32, 33):
                raise ResourceBusy("Workspace resource is busy.") from None
            raise ToolError(
                "Operation failed. Check device, scope and file availability."
            ) from None
        try:
            self._audit(request, label, "completed")
        except Exception:
            raise ToolError(
                "Action dispatched but final receipt unavailable. Verify before retrying."
            ) from None
        return result
