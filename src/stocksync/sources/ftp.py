"""Download a supplier catalogue from an FTP / FTPS account."""

from __future__ import annotations

import contextlib
import ftplib
import ssl
from collections.abc import Callable, Mapping
from pathlib import Path
from urllib.parse import urlsplit

from stocksync.envsubst import MissingVariableError, expand
from stocksync.sources.base import Delivery, FetchOutcome, Source

FtpFactory = Callable[[bool], ftplib.FTP]


def _default_factory(tls: bool) -> ftplib.FTP:
    if tls:
        return ftplib.FTP_TLS(context=ssl.create_default_context(), timeout=60)
    return ftplib.FTP(timeout=60)


class FtpSource(Source):
    """`ftp://host[:port]/path/file.csv` or `ftps://...` (explicit TLS)."""

    def __init__(
        self,
        supplier_id: str,
        url_template: str,
        *,
        env: Mapping[str, str] | None = None,
        ftp_factory: FtpFactory = _default_factory,
    ) -> None:
        self.supplier_id = supplier_id
        self.name = f"ftp:{supplier_id}"
        self._template = url_template
        self._env = env
        self._factory = ftp_factory

    def fetch(self, staging: Path) -> FetchOutcome:
        outcome = FetchOutcome(source=self.name)
        prefix = self.supplier_id.upper()
        try:
            url = urlsplit(expand(self._template, self._env))
            user = expand(f"${{{prefix}_FTP_USER}}", self._env)
            password = expand(f"${{{prefix}_FTP_PASSWORD}}", self._env)
        except MissingVariableError as exc:
            outcome.error = str(exc)
            return outcome
        host = url.hostname or "unknown"
        remote = url.path.lstrip("/")
        target = staging / (Path(remote).name or f"{self.supplier_id}.csv")
        ftp = self._factory(url.scheme == "ftps")
        try:
            ftp.connect(host, url.port or 21)
            ftp.login(user, password)
            if isinstance(ftp, ftplib.FTP_TLS):
                ftp.prot_p()
            partial = target.with_suffix(target.suffix + ".part")
            with partial.open("wb") as handle:
                ftp.retrbinary(f"RETR {remote}", handle.write)
            partial.replace(target)
        except ftplib.all_errors as exc:
            outcome.error = f"{host}: {type(exc).__name__}: {exc}".replace(password, "***")
            return outcome
        finally:
            with contextlib.suppress(AttributeError, *ftplib.all_errors):
                ftp.quit()
            ftp.close()
        outcome.deliveries.append(
            Delivery(target, target.name, f"ftp:{host}", supplier_id=self.supplier_id)
        )
        return outcome
