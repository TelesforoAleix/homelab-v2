"""Session lock that keeps a second `runs` instance from starting."""

from contextlib import contextmanager

from homelab.tasks.store import RUNNER_LOCK as LOCK


class Refused(Exception):
    """Fixed startup refusal."""


@contextmanager
def runner_lock(connection):
    acquired = connection.execute("SELECT pg_try_advisory_lock(%s, %s)", LOCK).fetchone()[0]
    if not acquired:
        raise Refused("runner_active")
    try:
        yield
    finally:
        connection.execute("SELECT pg_advisory_unlock(%s, %s)", LOCK)
