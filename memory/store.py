"""Canonical memories and their scope. All timestamps are UTC Unix seconds."""

import hashlib
import re
import time
import unicodedata
from dataclasses import dataclass
from uuid import uuid4

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from ai.providers import AIError, Message
from database.store import Database
from security.private_text import check_memory, sensitive

KINDS = ("preference", "project", "knowledge", "document", "summary")


def normalized(value: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", value).casefold().split())


def project_key(project: str) -> str:
    key = normalized(project)
    if key and not re.fullmatch(r"[\w][\w .-]{0,79}", key):
        raise AIError("Use a project name of up to 80 letters, digits, spaces, dots or dashes.")
    check_memory(key)
    return key


@dataclass(frozen=True)
class Record:
    id: str
    project: str
    kind: str
    title: str
    body: str
    source: str
    created: int
    updated: int
    expires: int | None
    revision: int


FIELDS = "id,project,kind,title,body,source,created,updated,expires,revision"
SCOPE_FILTER = "project=:p OR (:pref AND project='' AND kind='preference')"


class MemoryStore:
    def __init__(self, db: Database):
        self.db = db
        with db.session() as s:
            s.execute(
                text("""CREATE TABLE IF NOT EXISTS memories (
                id TEXT PRIMARY KEY, project TEXT NOT NULL, kind TEXT NOT NULL, title TEXT NOT NULL,
                body TEXT NOT NULL, source TEXT NOT NULL, created INTEGER NOT NULL,
                updated INTEGER NOT NULL, expires INTEGER, revision INTEGER NOT NULL,
                fingerprint TEXT NOT NULL, title_key TEXT NOT NULL,
                UNIQUE(project,kind,fingerprint), UNIQUE(project,kind,title_key))""")
            )
            s.execute(
                text("""CREATE TABLE IF NOT EXISTS memory_vectors (
                memory_id TEXT NOT NULL REFERENCES memories(id) ON DELETE CASCADE,
                revision INTEGER NOT NULL, model TEXT NOT NULL, vector TEXT NOT NULL,
                PRIMARY KEY(memory_id,model))""")
            )

    def records(self, project: str, *, include_preferences=False) -> list[Record]:
        scope = project_key(project)
        now = int(time.time())
        with self.db.session() as s:
            s.execute(text("DELETE FROM memories WHERE expires <= :now"), {"now": now})
            rows = s.execute(
                text(
                    f"SELECT {FIELDS} FROM memories WHERE {SCOPE_FILTER} ORDER BY updated DESC,id"
                ),
                {"p": scope, "pref": include_preferences},
            )
            return [Record(**row) for row in rows.mappings()]

    def revisions(self, project: str, *, include_preferences=False) -> dict[str, int]:
        scope = project_key(project)
        with self.db.session() as s:
            s.execute(text("DELETE FROM memories WHERE expires <= :now"), {"now": int(time.time())})
            rows = s.execute(
                text(f"SELECT id,revision FROM memories WHERE {SCOPE_FILTER}"),
                {"p": scope, "pref": include_preferences},
            )
            return dict(rows.tuples().all())

    def projects(self) -> list[str]:
        with self.db.session() as s:
            return list(
                s.scalars(
                    text("""SELECT DISTINCT project FROM memories WHERE project!=''
                AND (expires IS NULL OR expires>:now) ORDER BY project"""),
                    {"now": int(time.time())},
                )
            )

    def save(
        self,
        project: str,
        kind: str,
        title: str,
        body: str,
        source: str = "",
        days: int | None = None,
        *,
        previous: Record | None = None,
    ) -> str:
        scope = project_key(project)
        title, body, source = title.strip(), body.strip(), source.strip()
        check_memory(title, body, source)
        if (
            kind not in KINDS
            or not 0 < len(title) <= 160
            or not 0 < len(body) <= 12000
            or len(source) > 256
            or days is not None
            and (type(days) is not int or not 0 <= days <= 3650)
            or kind == "project"
            and not scope
        ):
            raise AIError("Check memory type, project, content length and expiration.")
        now = int(time.time())
        params = dict(
            id=previous.id if previous else str(uuid4()),
            project=scope,
            kind=kind,
            title=title,
            body=body,
            source=source,
            now=now,
            expires=previous.expires
            if previous and days is None
            else (now + days * 86400 if days else None),
            fingerprint=hashlib.sha256(normalized(body).encode()).hexdigest(),
            title_key=normalized(title),
        )
        try:
            with self.db.session() as s:
                s.execute(text("DELETE FROM memories WHERE expires <= :now"), {"now": now})
                if previous:
                    params["rev"] = previous.revision
                    changed = s.execute(
                        text("""UPDATE memories SET kind=:kind,title=:title,
                        body=:body,source=:source,updated=:now,expires=:expires,revision=revision+1,
                        title_key=:title_key,fingerprint=:fingerprint
                        WHERE id=:id AND project=:project AND revision=:rev"""),
                        params,
                    )
                    if changed.rowcount != 1:
                        raise AIError("Memory changed or expired. Refresh before editing.")
                    s.execute(text("DELETE FROM memory_vectors WHERE memory_id=:id"), params)
                else:
                    s.execute(
                        text("""INSERT INTO memories VALUES (:id,:project,:kind,:title,:body,
                        :source,:now,:now,:expires,1,:fingerprint,:title_key)"""),
                        params,
                    )
        except IntegrityError:
            raise AIError(
                "A matching memory already exists in this scope. Edit the existing entry."
            ) from None
        return params["id"]

    def delete(self, record: Record) -> None:
        with self.db.session() as s:
            result = s.execute(
                text("DELETE FROM memories WHERE id=:id AND project=:p AND revision=:rev"),
                {"id": record.id, "p": record.project, "rev": record.revision},
            )
            if result.rowcount != 1:
                raise AIError("Memory changed or was deleted. Refresh before deleting.")


def summarize(messages: list[Message]) -> str:
    """Reviewable extract of the latest exchanges. No model calls or writes."""
    lines = []
    for index, message in enumerate(messages):
        if message.role == "system" or sensitive(message.content):
            continue
        neighbor = index + 1 if message.role == "user" else index - 1
        if 0 <= neighbor < len(messages) and sensitive(messages[neighbor].content):
            continue
        sentences = re.split(r"(?<=[.!?।])\s+|\n+", message.content.strip())
        if sentences and sentences[0]:
            sentence = next(
                (
                    s
                    for s in sentences
                    if re.search(
                        r"\b(decided|decision|agreed|next|todo|prefer|deadline)\b", s, re.I
                    )
                ),
                sentences[0],
            )
            lines.append(f"{message.role}: {sentence[:320]}")
    if not lines:
        raise AIError("No eligible conversation content to summarize.")
    return "\n".join(lines[-6:])
