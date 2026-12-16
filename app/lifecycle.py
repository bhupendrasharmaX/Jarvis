import logging
from collections.abc import Iterator
from contextlib import contextmanager
from time import monotonic

from sqlalchemy import text

from core.health import Health, check_health
from database.store import Database


class Application:
    def __init__(self, database: Database, logger: logging.Logger) -> None:
        self.database = database
        self.logger = logger
        self.running = False

    def health(self) -> Health:
        return check_health(self.database.probe)

    def recover(self) -> None:
        with self.database.session() as session:
            if session.execute(text("PRAGMA quick_check")).scalars().all() != ["ok"]:
                raise RuntimeError("Database recovery failed its integrity check.")
            if session.scalar(
                text("SELECT 1 FROM sqlite_master WHERE type='table' AND name='agent_tasks'")
            ):
                session.execute(
                    text("""UPDATE agent_tasks SET status='interrupted',
                        summary='JARVIS stopped before the final receipt. Review before retrying.'
                        WHERE status='running'""")
                )
        self.logger.warning("application.recovered")

    @contextmanager
    def run(self) -> Iterator[None]:
        if self.running:
            raise RuntimeError("Application already running")
        started = monotonic()
        try:
            self.database.open()
            self.running = True
            self.logger.info(
                "application.started", extra={"elapsed_ms": round((monotonic() - started) * 1000)}
            )
            yield
        finally:
            self.running = False
            self.database.close()
            self.logger.info("application.stopped")
