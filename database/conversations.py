from uuid import uuid4

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from ai.providers import AIError, Message
from database.store import Database
from security.private_text import retained, retained_turn

CLOUD_BUDGET_SCHEMA = """CREATE TABLE IF NOT EXISTS cloud_budget (
    day TEXT PRIMARY KEY, cents INTEGER NOT NULL)"""


def message_bytes(content: str) -> int:
    return len(content.encode("utf-8")) + 32


class Conversations:
    def __init__(self, db: Database) -> None:
        self.db = db
        with db.session() as session:
            for ddl in (
                """CREATE TABLE IF NOT EXISTS conversations (
                    id TEXT PRIMARY KEY, system TEXT NOT NULL)""",
                """CREATE TABLE IF NOT EXISTS turns (
                    conversation TEXT NOT NULL REFERENCES conversations(id), seq INTEGER NOT NULL,
                    prompt TEXT NOT NULL, reply TEXT NOT NULL, complete INTEGER NOT NULL,
                    PRIMARY KEY(conversation, seq))""",
                CLOUD_BUDGET_SCHEMA,
                """CREATE TABLE IF NOT EXISTS conversation_scopes (
                    conversation TEXT PRIMARY KEY REFERENCES conversations(id) ON DELETE CASCADE,
                    project TEXT NOT NULL)""",
            ):
                session.execute(text(ddl))

    def create(self, system: str, project: str = "") -> str:
        from memory.store import project_key

        scope = project_key(project)
        identifier = str(uuid4())
        with self.db.session() as session:
            session.execute(
                text("INSERT INTO conversations VALUES (:id,:system)"),
                {"id": identifier, "system": retained(system)},
            )
            if scope:
                session.execute(
                    text("INSERT INTO conversation_scopes VALUES (:id,:p)"),
                    {"id": identifier, "p": scope},
                )
        return identifier

    def scope(self, identifier: str) -> str:
        with self.db.session() as session:
            return (
                session.scalar(
                    text("SELECT project FROM conversation_scopes WHERE conversation=:id"),
                    {"id": identifier},
                )
                or ""
            )

    def saved(self, project: str = "") -> list[str]:
        with self.db.session() as session:
            return list(
                session.scalars(
                    text("""SELECT c.id FROM conversations c LEFT JOIN
                conversation_scopes s ON s.conversation=c.id WHERE coalesce(s.project,'')=:p
                ORDER BY c.rowid DESC"""),
                    {"p": project},
                )
            )

    def projects(self) -> list[str]:
        with self.db.session() as session:
            return list(session.scalars(text("SELECT DISTINCT project FROM conversation_scopes")))

    def forget(self, identifier: str) -> None:
        with self.db.session() as session:
            session.execute(text("DELETE FROM turns WHERE conversation=:id"), {"id": identifier})
            session.execute(text("DELETE FROM conversations WHERE id=:id"), {"id": identifier})

    def history(self, identifier: str) -> tuple[int, list[Message]]:
        with self.db.session() as session:
            system = session.scalar(
                text("SELECT system FROM conversations WHERE id=:id"), {"id": identifier}
            )
            if system is None:
                raise AIError("Unknown conversation.")
            messages = [Message("system", system)]
            seq = 0
            for number, prompt, reply, complete in session.execute(
                text(
                    "SELECT seq,prompt,reply,complete FROM turns "
                    "WHERE conversation=:id ORDER BY seq"
                ),
                {"id": identifier},
            ):
                seq = number
                if complete:
                    messages.extend((Message("user", prompt), Message("assistant", reply)))
            return seq, messages

    def context_history(self, identifier: str, byte_limit: int) -> tuple[int, list[Message]]:
        """Read the newest fitting complete turns and the sequence of the latest stored turn."""
        with self.db.session() as session:
            params = {"id": identifier}
            header = session.execute(
                text("""SELECT system,
                    coalesce((SELECT max(seq) FROM turns WHERE conversation=:id), 0)
                    FROM conversations WHERE id=:id"""),
                params,
            ).one_or_none()
            if header is None:
                raise AIError("Unknown conversation.")
            system, seq = header
            remaining = byte_limit - message_bytes(system)
            newest = []
            if remaining > 0:
                with session.execute(
                    text("""SELECT prompt,reply FROM turns
                        WHERE conversation=:id AND complete!=0 ORDER BY seq DESC"""),
                    params,
                ) as rows:
                    for prompt, reply in rows:
                        remaining -= message_bytes(prompt) + message_bytes(reply)
                        if remaining < 0:
                            break
                        newest.append((Message("user", prompt), Message("assistant", reply)))
            return seq, [Message("system", system), *(m for pair in reversed(newest) for m in pair)]

    def append(self, identifier: str, seq: int, prompt: str, reply: str, complete: bool) -> None:
        prompt, reply = retained_turn(prompt, reply)
        try:
            with self.db.session() as session:
                session.execute(
                    text("INSERT INTO turns VALUES (:id,:seq,:prompt,:reply,:complete)"),
                    dict(
                        id=identifier,
                        seq=seq,
                        prompt=prompt,
                        reply=reply,
                        complete=complete,
                    ),
                )
        except IntegrityError:
            raise AIError("Conversation changed concurrently. Reload its history.") from None

    def reserve(self, cents: int, daily_limit: int) -> None:
        if cents <= 0 or cents > daily_limit:
            raise AIError("Cloud request exceeds the configured budget.")
        with self.db.session() as session:
            result = session.execute(
                text("""
                INSERT INTO cloud_budget VALUES (date('now'), :cost)
                ON CONFLICT(day) DO UPDATE SET cents=cents+:cost WHERE cents+:cost<=:cap
            """),
                {"cost": cents, "cap": daily_limit},
            )
            if result.rowcount != 1:
                raise AIError("Daily cloud budget exhausted.")
