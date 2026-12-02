"""The report e-mail: one line on what was done, then only the matters to resolve."""

from __future__ import annotations

import datetime as dt
from pathlib import Path
from typing import Any

import httpx
import openpyxl
import pytest

from stocksync import mailer
from stocksync.ingest import IngestReport, Rejected
from stocksync.issues import ENGLISH, Issue
from stocksync.mailer import SmtpSettings, build_message
from stocksync.policy import ReportPolicy
from stocksync.report import (
    POLISH,
    Matter,
    ProblemGroup,
    Report,
    build_report,
    plural,
    polish,
    render,
)
from stocksync.settings import SettingsError
from tests.test_run import NOW, Setup


@pytest.fixture
def setup(tmp_path: Path) -> Setup:
    s = Setup(tmp_path)
    s.catalogue("a", {0: 5, 1: 0, 2: 7, 3: 1, 4: 1})
    s.catalogue("b", {0: 3, 5: 2, 6: 1, 7: 1, 8: 1})
    return s


def keys(report: Any) -> list[str]:
    return [g.key for g in report.groups]


def test_a_clean_run_is_two_lines(setup: Setup) -> None:
    policy = ReportPolicy.model_validate({"sections": {"shared_eans": False}})
    report = build_report(setup.run(apply=True), policy)
    assert report.subject == "✅ Stany zaktualizowane: 4 produkty, brak spraw"
    assert report.headline == "Zaktualizowano 4 produkty. Brak spraw do rozwiązania."
    assert report.groups == []
    text, _ = render(report)
    assert [line for line in text.splitlines() if line.strip()][:2] == [
        "✅ Zaktualizowano 4 produkty. Brak spraw do rozwiązania.",
        "30.09.2026, 01:00 - 01:00",
    ]
    assert "sprawy.xlsx" not in text


def test_matters_to_check_are_counted_in_the_subject(setup: Setup) -> None:
    report = build_report(setup.run(apply=True), ReportPolicy(), {"a": "Hurtownia A"})
    assert report.subject == "⚠️ Stany zaktualizowane: 4 produkty, 1 sprawa do sprawdzenia"
    (group,) = report.groups
    assert group.key == "shared_eans"
    (matter,) = group.matters
    assert (matter.ean, matter.sku, matter.name) == ("2000000000100", "SKU-1", "Item 1")
    assert (matter.supplier, matter.detail) == ("Hurtownia A, b", "Hurtownia A 5 + b 3 = 8")


def test_dry_run_is_a_preview(setup: Setup) -> None:
    report = build_report(setup.run(apply=False), ReportPolicy())
    assert report.subject == "[PODGLĄD] ⚠️ Podgląd: 4 produkty do zmiany, 1 sprawa do sprawdzenia"
    assert report.headline.startswith("Podgląd, nic nie wysłano: do aktualizacji 4 produkty.")


def test_stale_suppliers_are_the_matters_of_an_aborted_run(setup: Setup) -> None:
    result = setup.run(apply=True, freshness={"max_age_days": 2}, at=NOW + dt.timedelta(days=3))
    report = build_report(result, ReportPolicy(), {"a": "Hurtownia A", "b": "Hurtownia B"})
    assert report.subject == "❌ Aktualizacja stanów przerwana: 3 sprawy"
    assert report.headline.startswith("Nic nie zostało wysłane do BaseLinkera.")
    assert keys(report) == ["aborted", "held_suppliers"]
    held = report.groups[1]
    assert held.matters[0].detail == "Hurtownia A: katalog sprzed 3,0 dnia (limit 2)"
    assert held.matters[0].supplier == "Hurtownia A"
    assert "Zdobądź aktualny plik" in held.action


def test_api_outage(setup: Setup) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if b"updateInventoryProductsStock" in request.content:
            raise httpx.ConnectError("maintenance")
        forwarded = setup.http.post(
            "/connector.php", content=request.content, headers=dict(request.headers)
        )
        return httpx.Response(200, content=forwarded.content)

    result = setup.run(apply=True, http=httpx.Client(transport=httpx.MockTransport(handler)))
    report = build_report(result, ReportPolicy())
    assert report.subject.startswith("❌ Aktualizacja stanów przerwana")
    first = report.groups[0].matters[0].detail
    assert first.startswith("API BaseLinkera niedostępne od 01:00 (30.09)")
    assert "niezaktualizowane produkty: 4" in first


def test_hundreds_of_matters_keep_the_email_short(setup: Setup, tmp_path: Path) -> None:
    report = build_report(setup.run(apply=False), ReportPolicy())
    report.groups[0].matters.extend(Matter(f"matter {n}", ean=str(n)) for n in range(500))
    text, html = render(report)
    assert len(text.splitlines()) < 15
    assert "Ten sam EAN u kilku dostawców: 501" in text
    assert "matter 7" not in text and "matter 7" not in html
    assert "załącznik sprawy.xlsx" in text

    path = tmp_path / "sprawy.xlsx"
    report.write_problems_xlsx(path)
    sheet = openpyxl.load_workbook(path).active
    assert sheet is not None
    rows = list(sheet.iter_rows(values_only=True))
    assert rows[0] == ("Grupa", "Co zrobić", "Dostawca", "EAN", "SKU", "Nazwa", "Szczegóły")
    assert len(rows) == 1 + 501
    assert rows[1][:6] == (
        "Ten sam EAN u kilku dostawców",
        "Stany zsumowano. Sprawdź, czy to na pewno ten sam produkt.",
        "a, b", "2000000000100", "SKU-1", "Item 1",
    )  # fmt: skip
    assert sheet.auto_filter.ref == "A1:G502"


def test_abort_reason_is_spelled_out_in_the_email(setup: Setup) -> None:
    result = setup.run(apply=True, guards={"max_zeroed_products": 0.0})
    text, _ = render(build_report(result, ReportPolicy()))
    assert "AKTUALIZACJA PRZERWANA" in text
    assert "przebieg wyzerowałby 1 z" in text


def test_informational_groups_are_off_by_default(setup: Setup) -> None:
    result = setup.run(apply=False)
    assert "unmatched" not in keys(build_report(result, ReportPolicy()))


def test_an_unrecognised_file_is_a_matter(setup: Setup) -> None:
    result = setup.run(apply=False)
    result.ingest = IngestReport(
        rejected=[Rejected("cennik.csv", "inbox", Issue("unrecognised"), Path("x"))]
    )
    report = build_report(result, ReportPolicy.model_validate({"sections": {"shared_eans": False}}))
    (group,) = report.groups
    assert group.key == "rejected_files"
    assert [m.detail for m in group.matters] == [
        "cennik.csv (inbox): nie pasuje do żadnego dostawcy (nadawca, nazwa pliku, nagłówek)"
    ]
    (issue,) = result.attention
    assert str(issue).startswith("file cennik.csv (inbox) not recognised")


def test_html_escapes_catalogue_content(setup: Setup) -> None:
    result = setup.run(apply=False)
    result.ingest = IngestReport(
        rejected=[Rejected("<script>x</script>.csv", "inbox", Issue("unrecognised"), Path("x"))]
    )
    result.abort_reasons.append(Issue("api_error", {"error": "<script>alert(1)</script>"}))
    _, html = render(build_report(result, ReportPolicy()))
    assert "<script>alert" not in html
    assert "&lt;script&gt;" in html


@pytest.mark.parametrize(
    ("n", "text"),
    [(1, "1 zmiana"), (2, "2 zmiany"), (5, "5 zmian"), (12, "12 zmian"), (22, "22 zmiany"),
     (1080, "1080 zmian"), (0, "0 zmian")],
)  # fmt: skip
def test_polish_plural(n: int, text: str) -> None:
    assert plural(n, "zmiana", "zmiany", "zmian") == text


def test_polish_numbers_use_a_decimal_comma() -> None:
    issue = Issue("stale", {"supplier": "a", "age_days": 4.25, "limit_days": 3.0})
    assert polish(issue) == "a: katalog sprzed 4,2 dnia (limit 3)"
    assert "4.2 days old" in str(issue)


def test_every_issue_code_has_a_polish_text() -> None:
    assert set(ENGLISH) == set(POLISH)


SMTP_ENV = {
    "SMTP_HOST": "mail.example",
    "SMTP_SECURITY": "none",
    "REPORT_FROM": "reports@example.invalid",
    "REPORT_TO": "owner@example.invalid, ops@example.invalid",
}


def test_smtp_settings() -> None:
    settings = SmtpSettings.from_env(SMTP_ENV)
    assert settings is not None
    assert settings.port == 25
    assert settings.recipients == ("owner@example.invalid", "ops@example.invalid")
    assert SmtpSettings.from_env({}) is None
    with pytest.raises(SettingsError, match="REPORT_FROM and REPORT_TO"):
        SmtpSettings.from_env({"SMTP_HOST": "mail.example"})


def test_message_has_text_html_and_attachment(tmp_path: Path) -> None:
    attachment = tmp_path / "sprawy.xlsx"
    attachment.write_bytes(b"PK")
    settings = SmtpSettings.from_env(SMTP_ENV)
    assert settings is not None
    message = build_message(settings, "✅ Temat", "tekst", "<p>html</p>", [attachment])
    assert message["Subject"] == "✅ Temat"
    kinds = [part.get_content_type() for part in message.walk()]
    assert "text/plain" in kinds and "text/html" in kinds
    assert "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet" in kinds


def test_send_uses_the_configured_server(monkeypatch: pytest.MonkeyPatch) -> None:
    sent: dict[str, Any] = {}

    class FakeSMTP:
        def __init__(self, host: str, port: int, timeout: float) -> None:
            sent["server"] = (host, port)

        def __enter__(self) -> FakeSMTP:
            return self

        def __exit__(self, *args: object) -> None: ...

        def send_message(self, message: Any) -> None:
            sent["to"] = message["To"]

    monkeypatch.setattr(mailer.smtplib, "SMTP", FakeSMTP)
    settings = SmtpSettings.from_env(SMTP_ENV)
    assert settings is not None
    mailer.send(settings, build_message(settings, "s", "t", "<p>h</p>"))
    assert sent["server"] == ("mail.example", 25)
    assert sent["to"] == "owner@example.invalid, ops@example.invalid"


def test_spreadsheet_shows_formula_like_text_as_text(tmp_path: Path) -> None:
    formula = '=HYPERLINK("https://files.example/x","open")'
    matter = Matter("=1+1", supplier="=A1", ean="123", sku="=SKU", name=formula)
    group = ProblemGroup("unmatched", "=title", "=action", [matter])
    report = Report("s", "i", "ok", "h", "w", dry_run=False, groups=[group])
    path = tmp_path / "sprawy.xlsx"
    report.write_problems_xlsx(path)
    sheet = openpyxl.load_workbook(path).active
    assert sheet is not None
    cells = sheet[2]
    assert [c.data_type for c in cells] == ["s"] * 7
    assert cells[5].value == formula
