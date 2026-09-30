"""Common interface of catalogue sources."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path


@dataclass(frozen=True, slots=True)
class Delivery:
    """One file obtained from a source, waiting to be recognised and archived."""

    path: Path
    original_name: str
    origin: str
    """Where it came from, safe to log: `http:host`, `ftp:host`, `imap:sender`, `inbox`."""
    supplier_id: str | None = None
    """Known when the source belongs to one supplier (its own link or FTP account)."""
    email_from: str | None = None
    email_subject: str | None = None


@dataclass(slots=True)
class FetchOutcome:
    """Result of asking one source for new files."""

    source: str
    deliveries: list[Delivery] = field(default_factory=list)
    unchanged_supplier: str | None = None
    """Set when the server confirmed the supplier's current file is still valid (HTTP 304)."""
    error: str | None = None
    notes: list[str] = field(default_factory=list)
    """Things worth reporting that are not errors (e.g. an e-mail without attachment)."""


class Source(ABC):
    """Something that can deliver catalogue files: a link, an FTP account, a mailbox, a folder."""

    name: str

    @abstractmethod
    def fetch(self, staging: Path) -> FetchOutcome:
        """Deliver new files into `staging` (or report that nothing changed / an error)."""
