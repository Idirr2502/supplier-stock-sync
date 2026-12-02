# supplier-stock-sync

[![CI](https://github.com/Idirr2502/supplier-stock-sync/actions/workflows/ci.yml/badge.svg)](https://github.com/Idirr2502/supplier-stock-sync/actions/workflows/ci.yml)

Nightly stock synchronisation from many supplier catalogues into a **BaseLinker**
inventory. Catalogues arrive as CSV, XLSX or XLS, by download link, FTP, e-mail or a
shared folder. Each supplier is described by **one YAML file**, so a new supplier needs
no code. Safety rules stop a broken supplier file from emptying the shop, and staff get
a **short e-mail** with only the matters they have to resolve.

*[Po polsku ↓](#po-polsku)*

![Demo: day 1 dry run and update, day 2 a broken supplier file and withdrawn products](docs/img/demo.gif)

## What it does

- **Collects catalogues** from download links (ETag, only changed files), FTP accounts,
  a shared mailbox (attachments) and an `inbox/` folder for files dropped by staff. It
  recognises the supplier by sender, file name or header row and never guesses when two
  suppliers match.
- **Reads every layout** from YAML: columns by index or header name, `;`/`,` detection,
  legacy encodings, several EANs in one cell, stock written as `12,0`, `>10`, `50+` or
  words.
- **Computes each product's stock**: summed across suppliers, the lowest value when one
  file repeats an EAN, never double-counting a product with several EANs.
- **Sends only what changed**, in batches within the API limit. It waits out a BaseLinker
  maintenance window (2 h by default) instead of failing, and a second run on the same
  data sends nothing.
- **Guards the shop**:
  - a stale, empty, shrunken or broken catalogue holds only that supplier, and its
    products are left as they are instead of being zeroed;
  - a run that would zero too much, or that points at the wrong catalogue, sends nothing.
- **Reports briefly**: one line on what was done and one line per group of matters,
  with every matter in an attached spreadsheet.
- **Runs unattended**: `stocksync serve` does the nightly run plus mailbox/inbox checks
  in one loop (runs never overlap), cleans up after 7 days, and keeps JSON logs with
  secrets redacted.
- **Dry run by default**: `--apply` is needed to send anything.

| The e-mail staff get | Its attachment, `sprawy.xlsx` |
|---|---|
| ![Report e-mail](docs/img/report-email.png) | ![sprawy.xlsx](docs/img/sprawy-xlsx.png) |

## Demo in four commands (offline, no BaseLinker account)

Everything runs in Docker with synthetic data and a mock of the BaseLinker API:

```bash
docker compose up -d --wait mock-api mailpit supplier-sites ftp greenmail
docker compose run --rm seed-intake                         # a supplier e-mails a file, staff drop two
docker compose run --rm stocksync                           # dry run: what would change
docker compose run --rm stocksync stocksync run --apply     # send it, then open http://localhost:8025
```

`docker compose run --rm simulate-day2` then plays "the next day": one supplier sends a
broken export, another withdraws three products. `docker compose down -v` cleans up.

## A supplier is one YAML file

```yaml
id: supplier_e
name: Supplier E              # shown in the report
format: csv                   # csv | xlsx | xls
columns:
  ean: 8                      # 0-based index or header name
  stock: 3
rules:
  split_multi_ean: true       # "5901234567890,5901234567891" in one cell
  stock_parse:
    text_values: { brak: 0 }  # words with a fixed meaning
source:
  type: http
  url: "${SUPPLIER_E_URL}"    # secrets stay in .env
match:
  email_from: ["*@supplier-e.example"]
  filename_patterns: ["stock_e_*"]
```

Unknown keys are rejected, so a typo fails loudly. Thresholds, schedule, retention and
report sections for each client are in [`config/policy.yaml`](config/policy.yaml).
Walkthrough: [adding a supplier](docs/adding-a-supplier.md).

## How it works

```mermaid
flowchart LR
    S[links · FTP · mailbox · inbox] --> R{recognise supplier}
    R --> X[extract with YAML rules] --> A[aggregate by EAN]
    A --> P[plan vs current BaseLinker stock]
    P --> G{guards}
    G -->|dry run / violation| E[report]
    G -->|--apply| U[update stock in batches] --> E
    E --> M[short e-mail + sprawy.xlsx]
```

Details: [architecture](docs/architecture.md) · [running & safety rules](docs/running.md)
· [catalogue intake](docs/catalogue-intake.md) · [BaseLinker API](docs/baselinker-api.md)

## Rebuilt from a legacy pipeline and verified against it

This project replaces an older nightly PowerShell + Python job. The original scripts
were run on the same synthetic catalogues as the new engine. Their output is kept as
golden files, and the tests require the new output to match it exactly, apart from
**declared, tested differences**. [Legacy rules](docs/legacy-rules.md) documents 12 legacy
defects (L1-L12) fixed in the new engine; the golden parity tests cover the deltas
listed in the [parity report](docs/parity-report.md) (e.g. an XLSX header dropped twice,
a whole run crashing on `12,0`, a supplier downloaded but never processed).

## Quality

- **Checks on every push (CI):** `ruff`, strict `mypy`, `pytest`, secret scanning
  (`gitleaks` over the full history, `detect-secrets`), and the whole Docker demo run end
  to end.
- **Stack:** Python 3.12, `uv`, Pydantic, httpx, openpyxl, FastAPI (mock only), Jinja2,
  structlog. No AI and no paid services: it runs at zero cost.

```bash
uv sync && uv run pytest --cov        # local development
```

### Testing, and why coverage is 94% rather than 100%

216 tests cover **94%** of the code (branch coverage).

What the tests cover:

| Area | How it is tested |
|---|---|
| Business rules (planning, guards, summing, disappearance, held suppliers) | 94-100%; every rule agreed with the client is a named scenario (e.g. *gone at one supplier but stocked by another*) |
| Parity with the legacy pipeline | the original scripts' output is the reference; every difference must be a declared delta, and a delta that stops applying fails the test |
| BaseLinker client and mock | batching, paging, the observed error envelope, outage retries, rate limit |
| Intake | a real local FTP server, a fake IMAP mailbox, HTTP `304`, recognition and ambiguity |
| The CLI and the Docker demo | end to end, with exit codes; the demo also runs in CI |

The tests were also **checked against two deliberate bugs**, applied one at a time and
then reverted: (1) in `pipeline.aggregate`, an EAN repeated within one supplier file took
the last row instead of the lowest quantity, and 3 tests failed (e.g.
`test_repeated_ean_in_one_file_uses_the_lowest_value_and_lists_rows`); (2) in
`AggregatedStock.total`, an EAN stocked by several suppliers took the last supplier
instead of the sum, and 11 tests failed (e.g. `test_same_ean_from_two_suppliers_is_summed`).
This was a manual spot check of those two rules, not a systematic mutation-testing run.

**What is deliberately not covered (the remaining 6%), and why:**
- signal handling of `stocksync serve` (SIGTERM/SIGINT wiring): the service loop itself
  is tested with a fake clock, and the wiring is three lines of standard library;
- SMTP failure branches and TLS/SSL connection variants, which need a real mail server;
- defensive branches for malformed third-party responses that cannot be produced
  without faking the library itself.

100% coverage is not a goal: past a point, tests written for the counter prove nothing
and slow every change. The aim is that **every behaviour someone relies on has a test
that fails when that behaviour breaks.**

## Project layout

```
src/stocksync/      engine, sources, planning, guards, BaseLinker client, report, CLI
suppliers/          one YAML per supplier
config/policy.yaml  thresholds, schedule, retention, report sections
mock_api/           BaseLinker API mock (FastAPI)
tools/              synthetic data generators, demo scripts
tests/              unit, parity (fixtures + golden files), end to end
docs/               architecture, running, intake, API notes, legacy rules, parity report
```

## Po polsku

**Automatyczna aktualizacja stanów magazynowych w BaseLinkerze na podstawie plików od
dostawców.**

**Problem.** Sklep internetowy na BaseLinkerze sprzedaje towar dziesięciu dostawców.
Każdy przysyła stany inaczej: plik do pobrania z linku, konto FTP, załącznik w mailu,
plik wrzucany ręcznie. Każdy ma też inny układ: CSV lub Excel, różne kolumny,
separatory, kodowania, stany typu `12,0`, `>10` czy „brak”. Dotychczasowy skrypt działał,
ale:
- jeden nietypowy zapis stanu przerywał całą aktualizację;
- pusty lub ucięty plik od dostawcy potrafił wyzerować stany w sklepie;
- nikt nie dostawał informacji, że coś poszło nie tak;
- dodanie dostawcy wymagało zmian w kodzie.

**Rozwiązanie.**
- **Dostawca to jeden plik konfiguracyjny.** Nowy dostawca nie wymaga programisty.
- **Pliki zbierane są ze wszystkich źródeł** (link, FTP, skrzynka, folder), a dostawca
  jest rozpoznawany automatycznie.
- **Stan produktu jest sumą od wszystkich dostawców,** a do BaseLinkera wysyłane są tylko
  zmiany. Działa też nocna przerwa techniczna API: system czeka, zamiast się poddać.
- **Bezpieczniki.** Stary, pusty albo uszkodzony plik wstrzymuje tylko tego dostawcę, a
  jego produkty zostają bez zmian (nie są zerowane). Podejrzanie duża zmiana nie wysyła
  niczego.
- **Krótki raport mailowy.** Mail mówi, ile produktów zaktualizowano i ile jest spraw do
  rozwiązania. Szczegóły są w załączonym Excelu z filtrem: dostawca, EAN, SKU, co zrobić.
- **Tryb podglądu** pokazuje zmiany bez wysyłania. Serwis działa sam: przebieg w nocy,
  a plik wrzucony w ciągu dnia jest przetwarzany od razu. Stare dane są czyszczone po
  7 dniach.

**Efekt.**
- Stany aktualizują się same każdej nocy.
- Błąd w pliku jednego dostawcy nie blokuje sprzedaży i nie zeruje sklepu.
- Pracownik dostaje jednego krótkiego maila z listą rzeczy do sprawdzenia, zamiast
  pilnować logów.
- Nowego dostawcę dodaje się w kilka minut.
- Nowy system zweryfikowano automatycznie na tych samych danych co stary: każda różnica
  jest opisana, a w dokumentacji opisano 12 naprawionych błędów starego rozwiązania
  (testy zgodności ze starym wynikiem obejmują różnice z raportu zgodności).
- Rozwiązanie nie korzysta z AI ani płatnych usług: zero kosztów utrzymania.

Wszystkie dane w repozytorium są syntetyczne; demo działa lokalnie w Dockerze (sekcja
[Demo](#demo-in-four-commands-offline-no-baselinker-account)).

## License

Proprietary, all rights reserved; see [LICENSE](LICENSE). The code is shared for
evaluation only. For a deployment, get in touch.
