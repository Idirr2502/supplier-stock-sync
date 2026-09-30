"""Sending the run report by e-mail (SMTP; settings in `.env`)."""

from __future__ import annotations

import os
import smtplib
import ssl
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from email.message import EmailMessage
from pathlib import Path
from typing import Literal

from stocksync.settings import SettingsError

Security = Literal["starttls", "ssl", "none"]
MEDIA_TYPES = {
    ".csv": ("text", "csv"),
    ".xlsx": ("application", "vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
}


@dataclass(frozen=True, slots=True)
class SmtpSettings:
    host: str
    port: int
    sender: str
    recipients: tuple[str, ...]
    user: str = ""
    password: str = ""
    security: Security = "starttls"

    def __repr__(self) -> str:
        return f"SmtpSettings(host={self.host!r}, port={self.port}, password=***)"

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> SmtpSettings | None:
        """None when SMTP_HOST is not set (reports are then only written to disk)."""
        env = os.environ if env is None else env
        if not env.get("SMTP_HOST"):
            return None
        security = (env.get("SMTP_SECURITY") or "starttls").lower()
        if security not in ("starttls", "ssl", "none"):
            raise SettingsError("SMTP_SECURITY must be starttls, ssl or none")
        recipients = tuple(a.strip() for a in (env.get("REPORT_TO") or "").split(",") if a.strip())
        if not recipients or not env.get("REPORT_FROM"):
            raise SettingsError("REPORT_FROM and REPORT_TO are required when SMTP_HOST is set")
        default_port = {"starttls": 587, "ssl": 465, "none": 25}[security]
        try:
            port = int(env.get("SMTP_PORT") or default_port)
        except ValueError as exc:
            raise SettingsError("SMTP_PORT must be an integer") from exc
        return cls(
            host=env["SMTP_HOST"],
            port=port,
            sender=env["REPORT_FROM"],
            recipients=recipients,
            user=env.get("SMTP_USER", ""),
            password=env.get("SMTP_PASSWORD", ""),
            security=security,  # type: ignore[arg-type]
        )


def build_message(
    settings: SmtpSettings, subject: str, text: str, html: str, attachments: Iterable[Path] = ()
) -> EmailMessage:
    message = EmailMessage()
    message["From"] = settings.sender
    message["To"] = ", ".join(settings.recipients)
    message["Subject"] = subject
    message.set_content(text)
    message.add_alternative(html, subtype="html")
    for path in attachments:
        maintype, subtype = MEDIA_TYPES.get(path.suffix.lower(), ("application", "octet-stream"))
        message.add_attachment(
            path.read_bytes(), maintype=maintype, subtype=subtype, filename=path.name
        )
    return message


def send(settings: SmtpSettings, message: EmailMessage, *, timeout: float = 60) -> None:
    context = ssl.create_default_context()
    smtp: smtplib.SMTP
    if settings.security == "ssl":
        smtp = smtplib.SMTP_SSL(settings.host, settings.port, timeout=timeout, context=context)
    else:
        smtp = smtplib.SMTP(settings.host, settings.port, timeout=timeout)
    with smtp:
        if settings.security == "starttls":
            smtp.starttls(context=context)
        if settings.user:
            smtp.login(settings.user, settings.password)
        smtp.send_message(message)
