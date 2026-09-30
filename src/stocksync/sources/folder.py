"""Files dropped into the inbox folder by a person (or by any other tool)."""

from __future__ import annotations

import time
from collections.abc import Callable
from pathlib import Path

from stocksync.sources.base import Delivery, FetchOutcome, Source


class FolderInbox(Source):
    """Picks up files from `inbox/` once they have stopped changing."""

    name = "inbox"

    def __init__(
        self, inbox: Path, *, settle_seconds: float = 10.0, clock: Callable[[], float] = time.time
    ) -> None:
        self.inbox = inbox
        self._settle = settle_seconds
        self._clock = clock

    def fetch(self, staging: Path) -> FetchOutcome:
        outcome = FetchOutcome(source=self.name)
        self.inbox.mkdir(parents=True, exist_ok=True)
        now = self._clock()
        for path in sorted(self.inbox.iterdir()):
            if not path.is_file() or path.name.startswith((".", "~$")) or path.suffix == ".part":
                continue
            if now - path.stat().st_mtime < self._settle:
                continue
            outcome.deliveries.append(Delivery(path, path.name, "inbox"))
        return outcome
