"""`stocksync serve`: one loop that runs on schedule and reacts to new files."""

from __future__ import annotations

import datetime as dt
import threading
from collections.abc import Callable
from dataclasses import dataclass

from stocksync.logs import get_logger
from stocksync.policy import ServicePolicy


def next_run_time(after: dt.datetime, times: list[str]) -> dt.datetime:
    """The first scheduled time strictly after `after` (local time, aware)."""
    candidates = []
    for day in (after.date(), after.date() + dt.timedelta(days=1)):
        for value in times:
            at = dt.datetime.combine(day, dt.time.fromisoformat(value)).astimezone()
            if at > after:
                candidates.append(at)
    return min(candidates)


@dataclass
class ServiceActions:
    full_run: Callable[[], object]
    """Fetch every source, then sync."""
    poll: Callable[[], int]
    """Check mailbox + inbox; returns how many new catalogues were accepted."""
    run_archive: Callable[[], object]
    """Sync from the archive as it is (after `poll` found something new)."""


def serve(
    actions: ServiceActions,
    policy: ServicePolicy,
    *,
    stop: threading.Event,
    now: Callable[[], dt.datetime] = lambda: dt.datetime.now().astimezone(),
) -> None:
    log = get_logger(component="service")
    poll_every = dt.timedelta(minutes=policy.poll_minutes)
    next_full = next_run_time(now(), policy.run_at)
    next_poll = now()
    log.info("service.start", next_full_run=next_full.isoformat())
    while not stop.is_set():
        current = now()
        try:
            if current >= next_full:
                next_full = next_run_time(current, policy.run_at)
                actions.full_run()
                next_poll = now() + poll_every
                log.info("service.next", next_full_run=next_full.isoformat())
            elif current >= next_poll:
                next_poll = current + poll_every
                if actions.poll():
                    actions.run_archive()
                next_poll = max(next_poll, now())
        except Exception:
            log.exception("service.run_failed")
            next_poll = now() + poll_every
        wait = (min(next_full, next_poll) - now()).total_seconds()
        stop.wait(max(1.0, wait))
    log.info("service.stop")
