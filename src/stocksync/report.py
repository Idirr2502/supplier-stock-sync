"""The run report: a short e-mail plus the list of matters to resolve as an attachment."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import openpyxl
from jinja2 import Environment, PackageLoader, StrictUndefined, select_autoescape
from openpyxl.styles import Font

from stocksync.issues import Issue
from stocksync.models import SkipReason
from stocksync.planning import UpdatePlan
from stocksync.policy import ReportPolicy
from stocksync.run import RunResult, RunStatus

POLISH: dict[str, str] = {
    "no_catalogue": "{supplier}: nie otrzymano jeszcze żadnego katalogu",
    "stale": "{supplier}: katalog sprzed {age_days:.1f} dnia (limit {limit_days:g})",
    "unreadable": "{supplier}: nie da się odczytać katalogu ({error})",
    "no_rows": "{supplier}: katalog nie zawiera żadnego poprawnego wiersza",
    "skipped_rows": "{supplier}: odrzucono {share:.0%} wierszy (limit {limit:.0%}), "
    "możliwa zmiana układu pliku",
    "shrunk": "{supplier}: katalog skurczył się z {before} do {now} EAN-ów "
    "(-{share:.0%}, limit {limit:.0%}), prawdopodobnie niepełny eksport",
    "no_usable_supplier": "żaden katalog dostawcy nie nadaje się do użycia",
    "too_many_zeros": "przebieg wyzerowałby {count} z {total} produktów ({share:.0%}, "
    "limit {limit:.0%}), sprawdź pliki dostawców",
    "too_many_unmatched": "{count} z {total} EAN-ów z katalogów nie istnieje w BaseLinkerze "
    "({share:.0%}, limit {limit:.0%}), czy skonfigurowano właściwy katalog?",
    "api_error": "błąd API BaseLinkera: {error}",
    "update_stopped": "wysyłka przerwana po {sent} z {total} partii: {error}",
    "rejected_products": "BaseLinker odrzucił produkty: {count}",
    "source_error": "{source}: {error}",
    "file_rejected": "{file} ({origin}): {reason}",
    "not_catalogue": "to nie jest plik katalogu (CSV, XLSX, XLS)",
    "ambiguous": "pasuje do kilku dostawców ({suppliers}) według: {method}",
    "unrecognised": "nie pasuje do żadnego dostawcy (nadawca, nazwa pliku, nagłówek)",
    "unknown_supplier": "nieznany dostawca {supplier}",
    "wrong_format": "{supplier} wysyła pliki {expected}, a przyszedł plik {got}",
}
METHODS = {"email": "nadawca", "filename": "nazwa pliku", "header": "nagłówek", "source": "źródło"}
SKIP_REASONS = {
    SkipReason.MISSING_COLUMNS: "brak wymaganych kolumn",
    SkipReason.EMPTY_EAN: "pusty EAN",
    SkipReason.EMPTY_STOCK: "pusty stan",
    SkipReason.INVALID_EAN: "nieprawidłowy EAN",
    SkipReason.UNPARSEABLE_STOCK: "nieczytelny stan",
}


class _PlFloat(float):
    """A float that formats with a decimal comma."""

    def __format__(self, spec: str) -> str:
        return format(float(self), spec).replace(".", ",")


def polish(issue: Issue, names: Mapping[str, str] | None = None) -> str:
    """The issue in Polish; supplier ids are replaced by their display names."""
    params: dict[str, Any] = {
        k: _PlFloat(v) if isinstance(v, float) else v for k, v in issue.params.items()
    }
    if names and isinstance(supplier := params.get("supplier"), str):
        params["supplier"] = names.get(supplier, supplier)
    if isinstance(method := params.get("method"), str):
        params["method"] = METHODS.get(method, method)
    for key, value in params.items():
        if isinstance(value, Issue):
            params[key] = polish(value, names)
    return POLISH[issue.code].format(**params)


def plural(n: int, one: str, few: str, many: str) -> str:
    """Polish plural: 1 zmiana, 2-4 zmiany (but 12-14 zmian), 5+ zmian."""
    if n == 1:
        return f"{n} {one}"
    if n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14):
        return f"{n} {few}"
    return f"{n} {many}"


def _products(n: int) -> str:
    return plural(n, "produkt", "produkty", "produktów")


def _matters(n: int) -> str:
    return plural(n, "sprawa", "sprawy", "spraw")


@dataclass(frozen=True, slots=True)
class Matter:
    """One thing for a person to resolve: one row of sprawy.xlsx."""

    detail: str
    supplier: str = ""
    ean: str = ""
    sku: str = ""
    name: str = ""


@dataclass(slots=True)
class ProblemGroup:
    key: str
    title: str
    action: str
    """What the person should do, said once for the whole group."""
    matters: list[Matter]
    critical: bool = False
    """Also spelled out in the e-mail body (the reason a run was aborted)."""


@dataclass(slots=True)
class Report:
    subject: str
    icon: str
    tone: str
    headline: str
    when: str
    dry_run: bool
    groups: list[ProblemGroup] = field(default_factory=list)

    @property
    def problem_count(self) -> int:
        return sum(len(g.matters) for g in self.groups)

    def write_problems_xlsx(self, path: Path) -> None:
        """Every matter as a filterable spreadsheet (the e-mail attachment)."""
        workbook = openpyxl.Workbook()
        sheet = workbook.active
        assert sheet is not None
        sheet.title = "Sprawy"
        sheet.append(["Grupa", "Co zrobić", "Dostawca", "EAN", "SKU", "Nazwa", "Szczegóły"])
        for group in self.groups:
            for m in group.matters:
                sheet.append(
                    [group.title, group.action, m.supplier, m.ean, m.sku, m.name, m.detail]
                )
                for cell in sheet[sheet.max_row]:
                    cell.data_type = "s"
        for cell in sheet[1]:
            cell.font = Font(bold=True)
        widths = {"A": 34, "B": 50, "C": 18, "D": 16, "E": 14, "F": 36, "G": 70}
        for column, width in widths.items():
            sheet.column_dimensions[column].width = width
        sheet.freeze_panes = "A2"
        sheet.auto_filter.ref = sheet.dimensions
        workbook.save(path)


def _labels(plan: UpdatePlan, ean: str) -> tuple[str, str]:
    product_id = plan.resolution.product_for_ean.get(ean)
    return plan.labels.get(product_id, ("", "")) if product_id else ("", "")


def build_report(
    result: RunResult, policy: ReportPolicy, names: Mapping[str, str] | None = None
) -> Report:
    """`names`: supplier id -> display name (the `name:` in the supplier YAML)."""
    names = names or {}
    groups = [g for g in _groups(result, policy, names) if g.matters]
    problems = sum(len(g.matters) for g in groups)
    plan, update = result.plan, result.update
    planned = len(plan.changes) if plan else 0
    preview = "[PODGLĄD] " if result.dry_run else ""

    if result.status is RunStatus.ABORTED:
        icon, tone = "❌", "error"
        sent = update.counter if update else 0
        done = (
            f"Wysłano {sent} z {_products(planned)}, pozostałe nie zostały zaktualizowane."
            if sent
            else "Nic nie zostało wysłane do BaseLinkera."
        )
        subject = f"{preview}❌ Aktualizacja stanów przerwana: {_matters(problems)}"
    else:
        icon, tone = ("⚠️", "warning") if problems else ("✅", "ok")
        if result.dry_run:
            done = f"Podgląd, nic nie wysłano: do aktualizacji {_products(planned)}."
        elif planned:
            done = f"Zaktualizowano {_products(update.counter if update else planned)}."
        else:
            done = "Stany były aktualne, nic nie trzeba było zmieniać."
        tail = f"{_matters(problems)} do sprawdzenia" if problems else "brak spraw"
        subject = f"{preview}{icon} Stany zaktualizowane: {_products(planned)}, {tail}"
        if result.dry_run:
            subject = f"{preview}{icon} Podgląd: {_products(planned)} do zmiany, {tail}"

    todo = (
        f"Do rozwiązania: {_matters(problems)} (lista w załączniku sprawy.xlsx)."
        if problems
        else "Brak spraw do rozwiązania."
    )
    finished = result.finished_at or result.started_at
    when = f"{result.started_at:%d.%m.%Y}, {result.started_at:%H:%M} - {finished:%H:%M}"
    return Report(subject, icon, tone, f"{done} {todo}", when, result.dry_run, groups)


def _groups(
    result: RunResult, policy: ReportPolicy, names: Mapping[str, str]
) -> list[ProblemGroup]:
    plan = result.plan
    sections = policy.sections

    def name(supplier_id: str) -> str:
        return names.get(supplier_id, supplier_id)

    groups: list[ProblemGroup] = []
    aborted = [Matter(polish(i, names)) for i in result.abort_reasons]
    if result.api_unavailable_since:
        since = result.api_unavailable_since
        aborted.insert(0, Matter(
            f"API BaseLinkera niedostępne od {since:%H:%M} ({since:%d.%m}); "
            f"niezaktualizowane produkty: {len(result.unsent_products)}. "
            "Następny przebieg spróbuje ponownie."
        ))  # fmt: skip
    groups.append(ProblemGroup("aborted", "Aktualizacja przerwana", "", aborted, critical=True))

    if plan and sections.held_suppliers:
        groups.append(ProblemGroup(
            "held_suppliers", "Brak aktualnych stanów od dostawcy",
            "Produkty tych dostawców pozostawiono bez zmian. Zdobądź aktualny plik od dostawcy "
            "albo zaktualizuj stany ręcznie.",
            [Matter(polish(i, names), supplier=name(sid))
             for sid, o in plan.suppliers.items() for i in o.held],
        ))  # fmt: skip
    if result.ingest:
        groups.append(ProblemGroup(
            "source_errors", "Niedostępne źródła plików",
            "Do czasu naprawy używany jest ostatni otrzymany plik. Sprawdź link lub dane "
            "logowania w .env.",
            [Matter(f"{src}: {err}") for src, err in result.ingest.source_errors.items()],
        ))  # fmt: skip
        groups.append(ProblemGroup(
            "rejected_files", "Nierozpoznane pliki",
            "Pliki są w folderze rejected/. Popraw nazwę pliku albo reguły match: dostawcy "
            "i wrzuć plik ponownie.",
            [Matter(f"{r.original_name} ({r.origin}): {polish(r.reason, names)}")
             for r in result.ingest.rejected],
        ))  # fmt: skip
    if plan and result.update and result.update.warnings:
        groups.append(ProblemGroup(
            "rejected_products", "Produkty odrzucone przez BaseLinkera",
            "Te produkty nie zostały zmienione.",
            [Matter(f"produkt {pid}: {msg}", sku=plan.labels.get(pid, ("", ""))[0],
                    name=plan.labels.get(pid, ("", ""))[1])
             for pid, msg in result.update.warnings.items()],
        ))  # fmt: skip
    if not plan:
        return groups

    agg, res = plan.aggregation, plan.resolution
    if sections.disappeared:
        groups.append(ProblemGroup(
            "disappeared", "Brak informacji o stanie, wymaga weryfikacji",
            "Produkt zniknął ze wszystkich katalogów, mógł zostać wycofany z oferty. "
            "Ustawiono stan 0.",
            [Matter(f"było {c.old}, jest 0", supplier=", ".join(map(name, c.suppliers)),
                    ean=", ".join(c.eans), sku=c.sku, name=c.name)
             for c in plan.changes if c.disappeared],
        ))  # fmt: skip
    if sections.repeated_in_file:
        groups.append(ProblemGroup(
            "repeated_in_file", "Ten sam EAN kilka razy w jednym pliku",
            "Użyto najniższej wartości. Sprawdź plik dostawcy.",
            [Matter(", ".join(f"wiersz {row}: {qty}" for row, qty in r.rows) + f"; użyto {r.used}",
                    supplier=name(r.supplier_id), ean=r.ean, sku=_labels(plan, r.ean)[0],
                    name=_labels(plan, r.ean)[1])
             for r in agg.repeated_in_supplier],
        ))  # fmt: skip
    if sections.shared_eans:
        groups.append(ProblemGroup(
            "shared_eans", "Ten sam EAN u kilku dostawców",
            "Stany zsumowano. Sprawdź, czy to na pewno ten sam produkt.",
            [Matter(" + ".join(f"{name(s)} {q}" for s, q in agg.stock[ean].contributions.items())
                    + f" = {agg.stock[ean].total}",
                    supplier=", ".join(map(name, agg.stock[ean].contributions)), ean=ean,
                    sku=_labels(plan, ean)[0], name=_labels(plan, ean)[1])
             for ean in agg.shared_eans],
        ))  # fmt: skip
    if sections.merged_products:
        groups.append(ProblemGroup(
            "merged_products", "Kilka EAN-ów jednego produktu",
            "Użyto najwyższej wartości, żeby jednego towaru nie liczyć podwójnie.",
            [Matter(", ".join(f"{e}: {q}" for e, q in m.eans) + f"; użyto {m.used}",
                    ean=", ".join(e for e, _ in m.eans),
                    sku=plan.labels.get(m.product_id, ("", ""))[0],
                    name=plan.labels.get(m.product_id, ("", ""))[1])
             for m in res.merged_products],
        ))  # fmt: skip
    if sections.unmatched:
        groups.append(ProblemGroup(
            "unmatched", "EAN-y bez produktu w BaseLinkerze",
            "Pominięto. Dodaj produkt w sklepie, jeśli ma być sprzedawany.",
            [Matter("brak produktu w sklepie", supplier=", ".join(map(name, u.contributions)),
                    ean=u.ean)
             for u in res.unmatched],
        ))  # fmt: skip
    if sections.skipped_rows:
        groups.append(ProblemGroup(
            "skipped_rows", "Odrzucone wiersze katalogów", "Te wiersze nie zostały użyte.",
            [Matter(f"wiersz {s.source_row}: {SKIP_REASONS[s.reason]} {s.detail}".strip(),
                    supplier=name(sid))
             for sid, o in plan.suppliers.items() if o.extract for s in o.extract.skipped],
        ))  # fmt: skip
    return groups


_ENV = Environment(
    loader=PackageLoader("stocksync", "templates"),
    autoescape=select_autoescape(["html", "html.j2"]),
    undefined=StrictUndefined,
    trim_blocks=True,
    lstrip_blocks=True,
)


def render(report: Report) -> tuple[str, str]:
    """(plain text, HTML) versions of the report."""
    return (
        _ENV.get_template("report.txt.j2").render(r=report),
        _ENV.get_template("report.html.j2").render(r=report),
    )
