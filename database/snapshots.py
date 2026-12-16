"""Verified SQLite snapshots and transactional, offline restore."""

import os
import shutil
import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from tempfile import NamedTemporaryFile
from time import monotonic
from uuid import uuid4

from database.conversations import CLOUD_BUDGET_SCHEMA

SNAPSHOT_ID = 0x4A525653


class SnapshotError(RuntimeError):
    pass


class IntegrityError(SnapshotError):
    pass


def _reader(path: Path) -> sqlite3.Connection:
    return sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=5)


def _verify(db: sqlite3.Connection, *, snapshot: bool = False) -> None:
    if db.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
        raise IntegrityError("SQLite integrity check failed.")
    if snapshot and db.execute("PRAGMA application_id").fetchone() != (SNAPSHOT_ID,):
        raise SnapshotError("Choose a snapshot created by JARVIS backup.")


def _reject_alias(database: Path, snapshot: Path) -> None:
    for path in (database, *_sidecars(database)):
        if path.resolve() == snapshot.resolve() or (
            path.exists() and snapshot.exists() and path.samefile(snapshot)
        ):
            raise SnapshotError("Choose a snapshot path outside the live database files.")


def _sidecars(database: Path) -> tuple[Path, ...]:
    return tuple(Path(str(database) + suffix) for suffix in ("-wal", "-shm", "-journal"))


def _copy_database(source: sqlite3.Connection, destination: sqlite3.Connection) -> None:
    deadline = monotonic() + 10

    def progress(status: int, remaining: int, total: int) -> None:
        nonlocal deadline
        if status == sqlite3.SQLITE_OK:
            deadline = monotonic() + 10
        elif status in {sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED} and monotonic() >= deadline:
            raise SnapshotError("SQLite is busy. Close other programs using this database.")

    source.backup(destination, pages=256, progress=progress, sleep=0.1)


def _publish(source: sqlite3.Connection, destination: Path) -> None:
    if destination.exists():
        raise SnapshotError("The backup destination already exists.")
    destination.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=destination.parent, suffix=".tmp", delete=False) as file:
        staged = Path(file.name)
    try:
        with closing(sqlite3.connect(staged)) as target:
            _copy_database(source, target)
            _verify(target)
            target.execute("PRAGMA journal_mode=DELETE").close()
            target.execute(f"PRAGMA application_id={SNAPSHOT_ID}")
            target.commit()
            _verify(target, snapshot=True)
        if os.name == "nt":
            staged.rename(destination)
        else:
            os.link(staged, destination)
    finally:
        staged.unlink(missing_ok=True)


def backup(database: Path, destination: Path) -> None:
    _reject_alias(database, destination)
    with closing(_reader(database)) as source:
        _publish(source, destination)


def _replace_corrupt(
    database: Path, snapshot: sqlite3.Connection, safety_directory: Path, stamp: str
) -> Path:
    preserved = safety_directory / f"corrupt-{stamp}"
    preserved.mkdir(parents=True)
    sidecars = _sidecars(database)
    for original in (database, *sidecars):
        if original.is_file():
            shutil.copy2(original, preserved / original.name)
    staged = database.with_name(f".restore-{stamp}.sqlite3")
    try:
        _publish(snapshot, staged)
        for original in sidecars:
            original.unlink(missing_ok=True)
        staged.replace(database)
    finally:
        staged.unlink(missing_ok=True)
    return preserved


def _restore_existing(database: Path, snapshot: sqlite3.Connection, safety_copy: Path) -> None:
    with closing(_reader(safety_copy)) as previous:
        has_budget = previous.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='cloud_budget'"
        ).fetchone()
        reservations = (
            previous.execute("SELECT day,cents FROM cloud_budget").fetchall() if has_budget else []
        )
    if not reservations:
        with closing(sqlite3.connect(database, timeout=5)) as target:
            _copy_database(snapshot, target)
        return

    # Merge on a temporary database so a failed restore leaves the live database intact.
    with closing(sqlite3.connect("")) as staged:
        _copy_database(snapshot, staged)
        with staged:
            staged.execute(CLOUD_BUDGET_SCHEMA)
            staged.executemany(
                """INSERT INTO cloud_budget(day,cents) VALUES (?,?)
                ON CONFLICT(day) DO UPDATE SET cents=max(cloud_budget.cents,excluded.cents)""",
                reservations,
            )
        with closing(sqlite3.connect(database, timeout=5)) as target:
            _copy_database(staged, target)


def restore(database: Path, source: Path, safety_directory: Path) -> Path | None:
    _reject_alias(database, source)
    with closing(_reader(source)) as snapshot:
        # Pin the validated image for the duration of the restore.
        snapshot.execute("BEGIN")
        _verify(snapshot, snapshot=True)
        safety_copy = None
        if database.exists():
            stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
            stamp = f"{stamp}-{uuid4().hex[:8]}"
            safety_copy = safety_directory / f"before-restore-{stamp}.sqlite3"
            try:
                backup(database, safety_copy)
            except IntegrityError:
                return _replace_corrupt(database, snapshot, safety_directory, stamp)
            except sqlite3.DatabaseError as error:
                if error.sqlite_errorcode not in (sqlite3.SQLITE_NOTADB, sqlite3.SQLITE_CORRUPT):
                    raise
                return _replace_corrupt(database, snapshot, safety_directory, stamp)
            _restore_existing(database, snapshot, safety_copy)
        else:
            _publish(snapshot, database)
    return safety_copy
