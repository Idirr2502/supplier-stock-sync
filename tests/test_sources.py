"""Catalogue sources: HTTP link, FTP account, shared mailbox, inbox folder."""

from __future__ import annotations

import ftplib
import imaplib
import socket
import ssl
import threading
from collections.abc import Iterator
from email.message import EmailMessage
from pathlib import Path
from typing import Any

import httpx
import pytest
from pyftpdlib.authorizers import DummyAuthorizer
from pyftpdlib.handlers import FTPHandler
from pyftpdlib.servers import FTPServer

from stocksync.envsubst import MissingVariableError, expand
from stocksync.sources import ftp, imap
from stocksync.sources.folder import FolderInbox
from stocksync.sources.ftp import FtpSource
from stocksync.sources.http import HttpSource, ValidatorCache
from stocksync.sources.imap import ImapMailbox, ImapSettings

SECRET = "tok3n-in-path"  # pragma: allowlist secret
FTP_PASSWORD = "s3cret"  # pragma: allowlist secret
WRONG_PASSWORD = "wrong-pass"  # pragma: allowlist secret


def test_expand_fills_and_names_missing_variables() -> None:
    assert expand("https://h/${A}/x?t=${B}", {"A": "p", "B": "q"}) == "https://h/p/x?t=q"
    with pytest.raises(MissingVariableError, match="SUPPLIER_X_URL is not set"):
        expand("${SUPPLIER_X_URL}", {})


def http_source(tmp_path: Path, handler: Any, **kw: Any) -> HttpSource:
    return HttpSource(
        "alpha",
        "${ALPHA_URL}",
        "csv",
        ValidatorCache(tmp_path / "cache.json"),
        http=httpx.Client(transport=httpx.MockTransport(handler)),
        env={"ALPHA_URL": f"https://files.example/{SECRET}/stock.csv?key={SECRET}"},
        sleep=lambda _: None,
        **kw,
    )


def test_http_download_then_not_modified(tmp_path: Path) -> None:
    seen: list[dict[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(dict(request.headers))
        if request.headers.get("if-none-match") == '"v1"':
            return httpx.Response(304)
        return httpx.Response(200, content=b"ean,stock\n1,2\n", headers={"ETag": '"v1"'})

    staging = tmp_path / "staging"
    staging.mkdir()
    first = http_source(tmp_path, handler).fetch(staging)
    (delivered,) = first.deliveries
    assert delivered.path.read_bytes() == b"ean,stock\n1,2\n"
    assert delivered.supplier_id == "alpha"
    assert delivered.origin == "http:files.example"

    second = http_source(tmp_path, handler).fetch(staging)
    assert second.deliveries == []
    assert second.unchanged_supplier == "alpha"
    assert seen[1]["if-none-match"] == '"v1"'


def test_http_errors_never_leak_the_url(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError(f"cannot reach {request.url}")

    staging = tmp_path / "s"
    staging.mkdir()
    outcome = http_source(tmp_path, handler).fetch(staging)
    assert outcome.error is not None
    assert SECRET not in outcome.error
    assert outcome.error == "files.example: ConnectError"


def test_http_missing_variable_is_reported(tmp_path: Path) -> None:
    source = HttpSource("alpha", "${NOPE}", "csv", ValidatorCache(tmp_path / "c.json"), env={})
    assert source.fetch(tmp_path).error == "environment variable NOPE is not set"


@pytest.fixture
def ftp_server(tmp_path: Path) -> Iterator[int]:
    root = tmp_path / "ftp_root"
    root.mkdir()
    (root / "stock.csv").write_text("ean,stock\n1,2\n", encoding="utf-8")
    authorizer = DummyAuthorizer()
    authorizer.add_user("demo", FTP_PASSWORD, str(root), perm="elr")
    handler = type("Handler", (FTPHandler,), {"authorizer": authorizer})
    server = FTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, kwargs={"timeout": 0.1})
    thread.start()
    yield server.socket.getsockname()[1]
    server.close_all()
    thread.join(timeout=5)


def test_ftp_download_with_env_credentials(tmp_path: Path, ftp_server: int) -> None:
    env = {"SUPPLIER_F_FTP_USER": "demo", "SUPPLIER_F_FTP_PASSWORD": FTP_PASSWORD}
    source = FtpSource("supplier_f", f"ftp://127.0.0.1:{ftp_server}/stock.csv", env=env)
    outcome = source.fetch(tmp_path)
    assert outcome.error is None
    (delivered,) = outcome.deliveries
    assert delivered.path.read_text(encoding="utf-8") == "ean,stock\n1,2\n"
    assert delivered.origin == "ftp:127.0.0.1"


def test_ftp_wrong_password_is_reported_without_it(tmp_path: Path, ftp_server: int) -> None:
    env = {"SUPPLIER_F_FTP_USER": "demo", "SUPPLIER_F_FTP_PASSWORD": WRONG_PASSWORD}
    source = FtpSource("supplier_f", f"ftp://127.0.0.1:{ftp_server}/stock.csv", env=env)
    outcome = source.fetch(tmp_path)
    assert outcome.error is not None and WRONG_PASSWORD not in outcome.error
    assert outcome.deliveries == []


def closed_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port: int = probe.getsockname()[1]
    return port


def test_ftp_unreachable_server_is_an_outcome_error(tmp_path: Path) -> None:
    env = {"SUPPLIER_F_FTP_USER": "demo", "SUPPLIER_F_FTP_PASSWORD": FTP_PASSWORD}
    source = FtpSource("supplier_f", f"ftp://127.0.0.1:{closed_port()}/stock.csv", env=env)
    outcome = source.fetch(tmp_path)
    assert outcome.error is not None and "ConnectionRefusedError" in outcome.error
    assert outcome.deliveries == []


def test_ftps_verifies_the_server_certificate() -> None:
    client = ftp._default_factory(True)
    assert isinstance(client, ftplib.FTP_TLS)
    assert client.context.verify_mode == ssl.CERT_REQUIRED
    assert client.context.check_hostname


def test_imaps_verifies_the_server_certificate(monkeypatch: pytest.MonkeyPatch) -> None:
    opened: dict[str, Any] = {}

    def fake_imap4_ssl(*args: Any, **kwargs: Any) -> object:
        opened.update(kwargs)
        return object()

    monkeypatch.setattr(imaplib, "IMAP4_SSL", fake_imap4_ssl)
    imap._default_factory(ImapSettings("mail.example", "u", "pw"))
    context = opened["ssl_context"]
    assert context.verify_mode == ssl.CERT_REQUIRED
    assert context.check_hostname


def mail(sender: str, subject: str, attachments: dict[str, bytes]) -> bytes:
    message = EmailMessage()
    message["From"], message["Subject"] = sender, subject
    message.set_content("Stock file attached.")
    for name, data in attachments.items():
        message.add_attachment(data, maintype="text", subtype="csv", filename=name)
    return bytes(message)


class FakeImap:
    """Just enough of imaplib.IMAP4 for the mailbox source."""

    def __init__(self, messages: dict[str, bytes]) -> None:
        self.messages = messages
        self.seen: set[str] = set()

    def login(self, user: str, password: str) -> None: ...
    def select(self, folder: str) -> None: ...
    def logout(self) -> None: ...

    def uid(self, command: str, *args: str) -> tuple[str, list[Any]]:
        if command == "SEARCH":
            unseen = [u for u in self.messages if u not in self.seen]
            return "OK", [" ".join(unseen).encode()]
        if command == "FETCH":
            return "OK", [(b"1 (BODY[] {n}", self.messages[args[0]]), b")"]
        if command == "STORE":
            self.seen.add(args[0])
            return "OK", []
        raise AssertionError(command)


def test_imap_collects_catalogue_attachments_and_marks_read(tmp_path: Path) -> None:
    fake = FakeImap(
        {
            "1": mail("Stock <stock@alpha.example>", "Daily", {"a.csv": b"x", "logo.png": b"p"}),
            "2": mail("someone@else.example", "Hello", {}),
        }
    )
    settings = ImapSettings("imap.example", "stock", "pw", ssl=False)
    mailbox = ImapMailbox(settings, imap_factory=lambda _: fake)  # type: ignore[arg-type,return-value]
    outcome = mailbox.fetch(tmp_path)
    (delivered,) = outcome.deliveries
    assert (delivered.original_name, delivered.email_from) == ("a.csv", "stock@alpha.example")
    assert delivered.email_subject == "Daily"
    assert outcome.notes == ["message from someone@else.example has no catalogue attachment"]
    assert fake.seen == {"1", "2"}
    assert mailbox.fetch(tmp_path).deliveries == []


def test_imap_connection_failure_is_an_outcome_error(tmp_path: Path) -> None:
    def refuse(_: ImapSettings) -> imaplib.IMAP4:
        raise ConnectionRefusedError

    outcome = ImapMailbox(ImapSettings("h", "u", "pw"), imap_factory=refuse).fetch(tmp_path)
    assert outcome.error == "h: ConnectionRefusedError"
    assert "pw" not in repr(ImapSettings("h", "u", "pw"))


def test_inbox_waits_until_a_file_stops_changing(tmp_path: Path) -> None:
    inbox = tmp_path / "inbox"
    inbox.mkdir()
    (inbox / "stock.csv").write_text("x", encoding="utf-8")
    (inbox / "copying.csv.part").write_text("x", encoding="utf-8")
    (inbox / "~$locked.xlsx").write_text("x", encoding="utf-8")
    mtime = (inbox / "stock.csv").stat().st_mtime

    early = FolderInbox(inbox, settle_seconds=10, clock=lambda: mtime + 5).fetch(tmp_path)
    assert early.deliveries == []
    late = FolderInbox(inbox, settle_seconds=10, clock=lambda: mtime + 11).fetch(tmp_path)
    assert [d.original_name for d in late.deliveries] == ["stock.csv"]
