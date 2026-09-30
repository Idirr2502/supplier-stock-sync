# Running the sync

## Commands

| Command | What it does |
|---|---|
| `stocksync run` | **Dry run** (default): collect catalogues, plan, check guards, write the report files. Sends nothing, records nothing, safe to repeat. |
| `stocksync run --apply` | Same, then sends the changes to BaseLinker and records what was applied. |
| `stocksync run --no-fetch` | Plan from the archive as it is, without asking the sources. |
| `stocksync serve --apply` | Long-running service: a full run at every `service.run_at` time, plus a check of the mailbox and `inbox/` every `service.poll_minutes`. A new catalogue there triggers a run at once. |
| `stocksync fetch` | Only collect catalogues into the archive. |
| `stocksync check-api` | Verify token, catalogue (inventory) and warehouse. |

`serve` runs everything in one loop, so two runs never overlap, however long one takes
(for example while waiting out a BaseLinker maintenance window). A run that fails is
logged, and the service carries on with the next scheduled one.

## Result of a run

| Status | Meaning | Exit code |
|---|---|---|
| **completed** | everything usable was synchronised; nothing needs attention | 0 |
| **completed with warnings** (`partial`) | synchronised, but something needs attention: a supplier was held, BaseLinker rejected some products, a source failed | 3 |
| **aborted** | nothing sent (a run-level guard), or sending stopped (BaseLinker error or unavailable longer than `api.outage_max_wait_minutes`) | 4 |

Configuration errors exit with 2, BaseLinker errors outside a run with 1.

Every run writes `<data>/reports/<time>[_dry-run]/`:
- `changes.csv`: product ID, SKU, name, old -> new stock, kind (increased, decreased,
  restocked, zeroed), suppliers, EANs, and a *verify* flag for products zeroed because
  they disappeared from every catalogue;
- `summary.json`: every section of the run report (suppliers used or held and why,
  rejected rows, shared EANs, EANs repeated in one file, products with several EANs,
  EANs unknown to BaseLinker, disappeared products, what was sent).

Logs are JSON lines on stderr and in `<data>/logs/stocksync.log` (a new file every
midnight). Known secrets (API token, passwords, supplier links) are replaced by `***`
in every field.

## Retention

Nothing piles up: at the end of every run, anything older than the `retention:` limits
in `config/policy.yaml` is deleted (default 7 days each, enough time to react to a problem).

| What | Setting | Note |
|---|---|---|
| run folders in `reports/` | `reports_days` | |
| unrecognised files in `rejected/` | `rejected_days` | |
| past catalogues in `archive/` | `archive_days` | the newest catalogue of each supplier is always kept |
| daily log files in `logs/` | `logs_days` | rotated by the logger itself |

In Docker the container logs are capped as well (10 MB x 3 files per service).

## Run report e-mail

Short on purpose: a report nobody reads after a week is useless, and a large shop can
have hundreds of matters. The e-mail (Polish, for the shop staff) says what was done in
one line, then gives **one line per group of matters**: how many, and what to do.
**Every single matter is in the attached `sprawy.xlsx`**, one row each, with columns to
filter (group, what to do, supplier, EAN, SKU, name, details).

```
Temat: ⚠️ Stany zaktualizowane: 1080 produktów, 4 sprawy do sprawdzenia

⚠️ Zaktualizowano 1080 produktów. Do rozwiązania: 4 sprawy (lista w załączniku sprawy.xlsx).

 - Nierozpoznane pliki: 1. Pliki są w folderze rejected/. Popraw nazwę pliku albo ...
 - Ten sam EAN kilka razy w jednym pliku: 1. Użyto najniższej wartości. Sprawdź plik dostawcy.
 - Ten sam EAN u kilku dostawców: 2. Stany zsumowano. Sprawdź, czy to ten sam produkt.
```

A clean run is two lines and has no attachment:
`✅ Zaktualizowano 1080 produktów. Brak spraw do rozwiązania.`
The only details spelled out in the e-mail are the reasons a run was **aborted**
(e.g. "API BaseLinkera niedostępne od 00:13; niezaktualizowane produkty: 480").

| Matter | Reported |
|---|---|
| run aborted (guard, BaseLinker error, API unavailable since HH:MM) | always, also in the e-mail body |
| source unavailable (link, FTP, mailbox) | always |
| file nobody could recognise | always |
| products rejected by BaseLinker | always |
| supplier without current stock data (held) | `report.sections.held_suppliers` |
| product gone from every catalogue, zeroed ("brak informacji o stanie, wymaga weryfikacji") | `disappeared` |
| same EAN twice in one file (lowest used) | `repeated_in_file` |
| same EAN at several suppliers (summed) | `shared_eans` (turn off if that is normal for the client) |
| several EANs of one product (highest used) | `merged_products` |
| catalogue EANs the shop does not sell | `unmatched`, off by default |
| rejected catalogue rows | `skipped_rows`, off by default |

Statistics and the full change table are not in the e-mail. They stay in the run folder
(`changes.csv`, `summary.json`, `report.html`, `sprawy.xlsx`).
`report.email_on: attention` sends only when there is something to resolve;
`report.email_dry_runs: true` also e-mails previews. Supplier names come from `name:` in
each supplier YAML.

## How the target stock is computed

For each product: the sum over its suppliers.

| Situation | Rule |
|---|---|
| Same EAN at several suppliers | summed; reported so a person can confirm it is one product |
| Same EAN twice in one file | lowest quantity (assumed error); rows reported |
| Several EANs of one product | highest quantity (one physical stock); reported |
| EAN gone from a supplier since last applied | that supplier contributes 0 (or its last quantity with `on_missing: keep`); the product is zeroed only if no other supplier has it, and flagged "verify: may have been withdrawn" |
| Supplier held (see below) | contributes what was applied from it last time; products only it supplies are left untouched |
| Product in the shop but in no catalogue | never touched |

Only products whose target differs from the current BaseLinker stock are sent. A second
run on the same data sends nothing.

## Guards

Set in `config/policy.yaml`.

**Supplier level: that supplier is held, the rest of the run goes on.**

| Check | Default |
|---|---|
| no catalogue received yet | n/a |
| catalogue older than `freshness.max_age_days` (supplier YAML may override) | 3 days |
| catalogue cannot be read (missing column, broken file) | n/a |
| catalogue has no usable rows | n/a |
| share of rejected rows above `guards.max_skipped_rows` | 20% |
| catalogue shrank by more than `guards.max_catalogue_shrink` vs last applied | 30% |

**Run level: nothing is sent.**

| Check | Default |
|---|---|
| no supplier catalogue can be used | n/a |
| run would zero more than `guards.max_zeroed_products` of the synced products | 10% |
| more than `guards.max_unmatched_eans` of catalogue EANs unknown to BaseLinker | 25% |

"Last applied" (`<data>/state/last_applied.json`) is written only after a successful
`--apply`. A dry run or an aborted run never changes it, so the next run compares
against what the shop really received.
