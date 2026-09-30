"""Runtime settings from environment variables (see `.env.example`)."""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from stocksync.baselinker.client import DEFAULT_URL
from stocksync.sources.imap import ImapSettings


class SettingsError(ValueError):
    """A required variable is missing or malformed."""


@dataclass(frozen=True, slots=True)
class BaseLinkerSettings:
    url: str
    token: str
    inventory_id: int
    warehouse_id: str

    def __repr__(self) -> str:
        return (
            f"BaseLinkerSettings(url={self.url!r}, inventory_id={self.inventory_id}, "
            f"warehouse_id={self.warehouse_id!r}, token=***)"
        )

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> BaseLinkerSettings:
        env = os.environ if env is None else env
        missing = [
            name
            for name in (
                "BASELINKER_API_TOKEN",
                "BASELINKER_INVENTORY_ID",
                "BASELINKER_WAREHOUSE_ID",
            )
            if not env.get(name)
        ]
        if missing:
            raise SettingsError(f"missing environment variables: {', '.join(missing)}")
        try:
            inventory_id = int(env["BASELINKER_INVENTORY_ID"])
        except ValueError as exc:
            raise SettingsError("BASELINKER_INVENTORY_ID must be an integer") from exc
        return cls(
            url=env.get("BASELINKER_API_URL") or DEFAULT_URL,
            token=env["BASELINKER_API_TOKEN"],
            inventory_id=inventory_id,
            warehouse_id=env["BASELINKER_WAREHOUSE_ID"],
        )


@dataclass(frozen=True, slots=True)
class Paths:
    """Where the service keeps its files (overridable for Docker and tests)."""

    data: Path
    suppliers: Path
    policy: Path

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> Paths:
        env = os.environ if env is None else env
        return cls(
            data=Path(env.get("STOCKSYNC_DATA_DIR") or "data"),
            suppliers=Path(env.get("STOCKSYNC_SUPPLIERS_DIR") or "suppliers"),
            policy=Path(env.get("STOCKSYNC_POLICY") or "config/policy.yaml"),
        )


def imap_from_env(env: Mapping[str, str] | None = None) -> ImapSettings | None:
    """The shared supplier mailbox, or None when IMAP_HOST is not set."""
    env = os.environ if env is None else env
    if not env.get("IMAP_HOST"):
        return None
    missing = [name for name in ("IMAP_USER", "IMAP_PASSWORD") if not env.get(name)]
    if missing:
        raise SettingsError(f"missing environment variables: {', '.join(missing)}")
    use_ssl = (env.get("IMAP_SSL") or "true").lower() not in ("0", "false", "no")
    try:
        port = int(env.get("IMAP_PORT") or (993 if use_ssl else 143))
    except ValueError as exc:
        raise SettingsError("IMAP_PORT must be an integer") from exc
    return ImapSettings(
        host=env["IMAP_HOST"],
        user=env["IMAP_USER"],
        password=env["IMAP_PASSWORD"],
        port=port,
        ssl=use_ssl,
        folder=env.get("IMAP_FOLDER") or "INBOX",
    )
