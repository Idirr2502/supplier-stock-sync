# Architecture

## One run

```mermaid
flowchart LR
    subgraph intake [Catalogue intake]
        H[supplier links<br/>HTTP, ETag] --> D
        F[FTP accounts] --> D
        M[shared mailbox<br/>IMAP] --> D
        I[inbox/ folder] --> D
        D{recognise<br/>supplier} -->|known| A[(archive/)]
        D -->|unknown / ambiguous| R[(rejected/)]
    end
    subgraph engine [Engine]
        A --> X[extract<br/>YAML rules]
        X --> G[aggregate<br/>sum across suppliers,<br/>lowest within a file]
        G --> P[plan<br/>target vs current stock]
        S[(last applied)] --> P
        B[BaseLinker snapshot<br/>EAN index + stock] --> P
        P --> Q{guards}
    end
    Q -->|dry run / violation| RP[report]
    Q -->|--apply| U[updateInventoryProductsStock<br/>batches of 1000, rate limited]
    U --> S
    U --> RP
    RP --> E[e-mail + sprawy.xlsx]
    RP --> F2[(reports/)]
```

1. **Intake** asks every source once. A file from a supplier's own link or FTP account
   belongs to that supplier; anything from the mailbox or the inbox is recognised by
   sender, file name or header row. Ambiguity is never guessed. See
   [catalogue-intake.md](catalogue-intake.md).
2. **Extract** reads the newest catalogue of each supplier with its YAML rules (columns
   by index or header name, delimiter, encoding, multi-EAN cells, how to read stock
   text) and turns every row into a record or a rejected row with a reason.
3. **Aggregate** merges by EAN: summed across suppliers, the lowest value when one file
   repeats an EAN.
4. **Plan** maps EANs to BaseLinker products and compares the target with the current
   stock: only differences are sent. Held suppliers keep their last applied share;
   disappeared EANs zero a product only when nobody else stocks it.
5. **Guards** hold a single supplier (stale, broken, shrunken file) or stop the whole run
   (too many zeros, too many unknown EANs). See [running.md](running.md).
6. **Apply** (only with `--apply`) sends batches within the API limit, waits out outages,
   and records "last applied" only after success.
7. **Report**: a short e-mail with one line per group of matters, every matter in
   `sprawy.xlsx`, full data in `reports/`.

## Modules

| Module | Responsibility |
|---|---|
| `config.py`, `policy.py` | supplier YAML and `config/policy.yaml`, validated with Pydantic (unknown keys are errors) |
| `readers/` | CSV (tolerant decoding, delimiter detection), XLSX, XLS -> rows of text |
| `normalize.py` | EAN cleaning, stock parsing (`12,0`, `>10`, words, negatives) |
| `pipeline.py` | extract, aggregate, resolve |
| `sources/`, `detect.py`, `catalogues.py`, `ingest.py` | intake: sources behind one `Source` interface, recognition, archive |
| `planning.py`, `guards.py`, `state.py` | what each product should hold; safety rules; last applied state |
| `baselinker/` | API client (retry policy, batches), typed responses, inventory snapshot |
| `ratelimit.py` | sliding-window limiter shared by the client and the mock |
| `run.py`, `run_files.py` | one run end to end, its files |
| `report.py`, `mailer.py`, `templates/` | the report e-mail and its attachment |
| `service.py`, `cli.py` | `stocksync serve` loop, command line |
| `retention.py`, `logs.py` | cleanup of old artefacts; JSON logs with secret redaction |
| `mock_api/` | FastAPI mock of the BaseLinker API for the demo and tests |

## Design choices

- **Configuration over code.** Everything that differs between suppliers or clients
  lives in YAML: a new supplier is a new file, a new threshold is one line.
- **Data in, data out.** Stages are plain functions over immutable records, so each is
  tested in isolation; classes are mostly data containers.
- **Safe by default.** Dry run unless `--apply`; a doubtful file holds its supplier
  instead of zeroing the shop; nothing is recorded as applied unless it was.
- **Verified against the original.** The legacy scripts ran on the same synthetic
  catalogues; every difference is a declared, tested delta (see
  [parity-report.md](parity-report.md)).
- **No paid services.** Standard library plus free open-source packages; the demo runs
  offline in Docker.
