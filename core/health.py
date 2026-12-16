from collections.abc import Callable
from dataclasses import dataclass

from sqlalchemy.exc import SQLAlchemyError


@dataclass(frozen=True)
class Health:
    healthy: bool
    database: str


def check_health(probe: Callable[[], bool]) -> Health:
    try:
        if probe():
            return Health(True, "ready")
    except (RuntimeError, OSError, SQLAlchemyError) as error:
        return Health(False, type(error).__name__)
    return Health(False, "probe failed")
