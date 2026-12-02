"""Collect catalogue attachments from a shared mailbox (IMAP)."""

from __future__ import annotations

import contextlib
import email
import imaplib
import ssl
from collections.abc import Callable
from dataclasses import dataclass
from email.message import EmailMessage
from email.policy import default as default_policy
from email.utils import parseaddr
from pathlib import Path

from stocksync.sources.base import Delivery, FetchOutcome, Source

CATALOGUE_EXTENSIONS = (".csv", ".xlsx", ".xls")


@dataclass(frozen=True, slots=True)
class ImapSettings:
    host: str
    user: str
    password: str
    port: int = 993
    ssl: bool = True
    folder: str = "INBOX"

    def __repr__(self) -> str:
        return f"ImapSettings(host={self.host!r}, user={self.user!r}, password=***)"


ImapFactory = Callable[[ImapSettings], imaplib.IMAP4]


def _default_factory(settings: ImapSettings) -> imaplib.IMAP4:
    if settings.ssl:
        context = ssl.create_default_context()
        return imaplib.IMAP4_SSL(settings.host, settings.port, ssl_context=context, timeout=60)
    return imaplib.IMAP4(settings.host, settings.port, timeout=60)


class ImapMailbox(Source):
    """The mailbox suppliers send their stock files to."""

    def __init__(self, settings: ImapSettings, *, imap_factory: ImapFactory = _default_factory):
        self.name = f"imap:{settings.user}@{settings.host}"
        self._settings = settings
        self._factory = imap_factory

    def fetch(self, staging: Path) -> FetchOutcome:
        outcome = FetchOutcome(source=self.name)
        try:
            imap = self._factory(self._settings)
        except (OSError, imaplib.IMAP4.error) as exc:
            outcome.error = f"{self._settings.host}: {type(exc).__name__}"
            return outcome
        try:
            imap.login(self._settings.user, self._settings.password)
            imap.select(self._settings.folder)
            _, found = imap.uid("SEARCH", "UNSEEN")
            for uid in found[0].decode().split():
                deliveries, sender = self._collect(imap, uid, staging)
                if not deliveries:
                    outcome.notes.append(f"message from {sender} has no catalogue attachment")
                outcome.deliveries.extend(deliveries)
                imap.uid("STORE", uid, "+FLAGS", "(\\Seen)")
        except (OSError, imaplib.IMAP4.error) as exc:
            outcome.error = f"{self._settings.host}: {type(exc).__name__}"
        finally:
            with contextlib.suppress(OSError, imaplib.IMAP4.error):
                imap.logout()
        return outcome

    def _collect(self, imap: imaplib.IMAP4, uid: str, staging: Path) -> tuple[list[Delivery], str]:
        _, data = imap.uid("FETCH", uid, "(BODY.PEEK[])")
        raw = next(part[1] for part in data if isinstance(part, tuple))
        message = email.message_from_bytes(raw, policy=default_policy)
        assert isinstance(message, EmailMessage)
        sender = parseaddr(str(message.get("From", "")))[1].lower()
        subject = str(message.get("Subject", ""))
        deliveries = []
        for n, part in enumerate(message.iter_attachments(), start=1):
            name = Path(part.get_filename() or f"attachment_{n}").name
            if not name.lower().endswith(CATALOGUE_EXTENSIONS):
                continue
            target = staging / f"mail_{uid}_{n}_{name}"
            payload = part.get_payload(decode=True)
            target.write_bytes(payload if isinstance(payload, bytes) else b"")
            deliveries.append(
                Delivery(target, name, f"imap:{sender}", email_from=sender, email_subject=subject)
            )
        return deliveries, sender
