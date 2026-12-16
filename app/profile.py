"""Exclusive profile ownership and previous-session detection."""

import os
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path


class ProfileBusy(RuntimeError):
    pass


@contextmanager
def profile_lock(profile: Path) -> Iterator[None]:
    profile.mkdir(parents=True, exist_ok=True)
    # Keep this file in place so all processes lock the same file.
    with (profile / "session.lock").open("ab") as handle:
        try:
            if os.name == "nt":
                import msvcrt

                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise ProfileBusy("This profile is in use. Close other JARVIS sessions.") from None
        yield


@contextmanager
def session_marker(profile: Path) -> Iterator[bool]:
    marker = profile / "session.unclean"
    interrupted = marker.exists()
    marker.touch()
    try:
        yield interrupted
    except KeyboardInterrupt:
        marker.unlink()
        raise
    else:
        marker.unlink()
