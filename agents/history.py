"""Durable execution receipts. Callers supply plan labels and outcome summaries."""

from time import time
from uuid import uuid4

from sqlalchemy import text

from database.store import Database
from tools.registry import ToolError

HISTORY_LIMIT = 100


class TaskHistory:
    def __init__(self, db: Database):
        self.db = db
        with db.session() as session:
            session.execute(
                text("""CREATE TABLE IF NOT EXISTS agent_tasks (
                    id TEXT PRIMARY KEY, intent TEXT NOT NULL, total INTEGER NOT NULL,
                    deadline REAL NOT NULL, started_utc TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    status TEXT NOT NULL DEFAULT 'running', summary TEXT NOT NULL DEFAULT '')""")
            )
            session.execute(
                text("""CREATE TABLE IF NOT EXISTS agent_events (
                    id INTEGER PRIMARY KEY, task TEXT NOT NULL
                        REFERENCES agent_tasks(id) ON DELETE CASCADE,
                    step INTEGER NOT NULL, tool TEXT NOT NULL, status TEXT NOT NULL,
                    utc TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""")
            )
            session.execute(
                text("CREATE INDEX IF NOT EXISTS agent_events_task ON agent_events(task)")
            )

    def start(self, intent: str, total: int, timeout: int) -> str:
        task_id = str(uuid4())
        now = time()
        with self.db.session() as session:
            session.execute(
                text("""INSERT INTO agent_tasks(id,intent,total,deadline)
                    VALUES (:id,:intent,:total,:deadline)"""),
                {"id": task_id, "intent": intent, "total": total, "deadline": now + timeout},
            )
            # Keep live workers' receipts. Allow a day for an overdue worker to finalize.
            session.execute(
                text("""DELETE FROM agent_tasks WHERE (status != 'running' OR deadline < :stale)
                    AND rowid NOT IN (SELECT rowid FROM agent_tasks ORDER BY rowid DESC LIMIT :n)
                    """),
                {"stale": now - 86400, "n": HISTORY_LIMIT},
            )
        return task_id

    def event(self, task_id: str, step: int, tool: str, status: str) -> None:
        with self.db.session() as session:
            change = session.execute(
                text("""INSERT INTO agent_events(task,step,tool,status)
                    SELECT id,:step,:tool,:status FROM agent_tasks
                    WHERE id=:id AND status='running' AND :step BETWEEN 0 AND total"""),
                {"id": task_id, "step": step, "tool": tool, "status": status},
            )
            if change.rowcount != 1:
                raise ToolError("Unable to log this step for the active task.")

    def finish(self, task_id: str, status: str, summary: str) -> None:
        if status == "running":
            raise ToolError("Choose a final task status.")
        with self.db.session() as session:
            change = session.execute(
                text("""UPDATE agent_tasks SET status=:status,summary=:summary
                    WHERE id=:id AND status='running'"""),
                {"id": task_id, "status": status, "summary": summary},
            )
            if change.rowcount != 1:
                raise ToolError("The task has already ended or is unavailable.")

    def recent(self) -> list[dict]:
        with self.db.session() as session:
            rows = session.execute(
                text("""WITH recent AS (
                    SELECT rowid AS position,* FROM agent_tasks ORDER BY rowid DESC LIMIT :n
                )
                SELECT t.id,t.intent,t.total,t.started_utc,t.deadline,t.status,t.summary,
                    e.step,e.tool,e.status AS event_status,e.utc
                FROM recent t LEFT JOIN agent_events e ON t.id=e.task
                ORDER BY t.position DESC,e.id"""),
                {"n": HISTORY_LIMIT},
            )
            tasks = {}
            now = time()
            for row in rows.mappings():
                if row["id"] not in tasks:
                    item = {
                        key: row[key]
                        for key in ("id", "intent", "total", "started_utc", "status", "summary")
                    }
                    if item["status"] == "running" and row["deadline"] <= now:
                        item["status"] = "interrupted"
                        item["summary"] = "Deadline passed without a final receipt."
                    item["events"] = []
                    tasks[row["id"]] = item
                if row["step"] is not None:
                    tasks[row["id"]]["events"].append(
                        {
                            "step": row["step"],
                            "tool": row["tool"],
                            "status": row["event_status"],
                            "utc": row["utc"],
                        }
                    )
            return list(tasks.values())
