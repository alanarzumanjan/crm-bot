"""Current time in one place, so tests can replace it."""

from datetime import datetime, timezone


def now() -> datetime:
    return datetime.now(timezone.utc)
