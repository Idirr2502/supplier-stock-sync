"""Structured JSON logging (structlog) with secret redaction."""

from __future__ import annotations

import logging
import sys
from collections.abc import Iterable, Mapping, MutableMapping
from logging.handlers import TimedRotatingFileHandler
from pathlib import Path
from typing import Any, TextIO

import structlog

SECRET_ENV_HINTS = ("TOKEN", "PASSWORD", "SECRET")


def secrets_from_env(env: Mapping[str, str]) -> list[str]:
    """Values of variables that may hold secrets: tokens, passwords, supplier links."""
    return [
        value
        for name, value in env.items()
        if value
        and len(value) >= 4
        and (
            any(hint in name for hint in SECRET_ENV_HINTS)
            or (name.startswith("SUPPLIER_") and name.endswith("_URL"))
        )
    ]


class Redactor:
    def __init__(self, secrets: Iterable[str]) -> None:
        self._secrets = sorted({s for s in secrets if s}, key=len, reverse=True)

    def redact(self, value: Any) -> Any:
        if isinstance(value, str):
            for secret in self._secrets:
                value = value.replace(secret, "***")
            return value
        if isinstance(value, dict):
            return {k: self.redact(v) for k, v in value.items()}
        if isinstance(value, list | tuple):
            return type(value)(self.redact(v) for v in value)
        return value

    def __call__(
        self, _logger: Any, _name: str, event: MutableMapping[str, Any]
    ) -> Mapping[str, Any]:
        return {key: self.redact(value) for key, value in event.items()}


class _Tee:
    """A file-like target writing each line to the console and, optionally, a log file."""

    def __init__(self, stream: TextIO | None, file_handler: logging.Handler | None) -> None:
        self._stream = stream
        self._file = file_handler

    def write(self, line: str) -> None:
        if self._stream is not None:
            self._stream.write(line)
        if self._file is not None and line.strip():
            record = logging.LogRecord(
                "stocksync", logging.INFO, "", 0, line.rstrip("\n"), None, None
            )
            self._file.handle(record)

    def flush(self) -> None:
        if self._stream is not None:
            self._stream.flush()


def configure(
    secrets: Iterable[str],
    *,
    stream: TextIO | None = None,
    console: bool = True,
    log_dir: Path | None = None,
    keep_days: int = 7,
) -> None:
    """JSON lines to `stream` (stderr by default, none with `console=False`), secrets redacted."""
    file_handler: logging.Handler | None = None
    if log_dir is not None:
        log_dir.mkdir(parents=True, exist_ok=True)
        file_handler = TimedRotatingFileHandler(
            log_dir / "stocksync.log", when="midnight", backupCount=keep_days, encoding="utf-8"
        )
        file_handler.setFormatter(logging.Formatter("%(message)s"))
    structlog.configure(
        processors=[
            structlog.processors.add_log_level,
            structlog.processors.TimeStamper(fmt="iso", utc=False),
            structlog.processors.format_exc_info,
            Redactor(secrets),
            structlog.processors.JSONRenderer(ensure_ascii=False),
        ],
        wrapper_class=structlog.make_filtering_bound_logger(logging.INFO),
        logger_factory=structlog.PrintLoggerFactory(
            _Tee((stream or sys.stderr) if console else None, file_handler)  # type: ignore[arg-type]
        ),
        cache_logger_on_first_use=False,
    )


def get_logger(**context: Any) -> Any:
    return structlog.get_logger(**context)
