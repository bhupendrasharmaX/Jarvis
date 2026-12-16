import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from sqlalchemy import URL, create_engine, event, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import ConnectionPoolEntry


class Database:
    def __init__(self, path: Path) -> None:
        self.path = path
        self._engine: Engine | None = None

    def open(self) -> None:
        if self._engine is not None:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        engine = create_engine(
            URL.create("sqlite+pysqlite", database=str(self.path.resolve())),
            connect_args={"timeout": 5, "autocommit": False},
        )

        # Configure connection-wide PRAGMAs outside the driver's initial transaction.
        @event.listens_for(engine, "connect")
        def initialize(connection: sqlite3.Connection, _: ConnectionPoolEntry) -> None:
            connection.autocommit = True
            try:
                connection.execute("PRAGMA foreign_keys=ON").close()
                mode = connection.execute("PRAGMA journal_mode=WAL").fetchone()
                if mode != ("wal",):
                    raise RuntimeError("SQLite WAL mode unavailable")
            finally:
                connection.autocommit = False

        try:
            with engine.connect() as connection:
                connection.execute(text("SELECT 1"))
        except BaseException:
            engine.dispose()
            raise
        self._engine = engine

    @contextmanager
    def session(self) -> Iterator[Session]:
        if self._engine is None:
            raise RuntimeError("Database is closed")
        with Session(self._engine) as session, session.begin():
            yield session

    def probe(self) -> bool:
        with self.session() as session:
            return session.scalar(text("SELECT 1")) == 1

    def close(self) -> None:
        if self._engine is not None:
            self._engine.dispose()
            self._engine = None
