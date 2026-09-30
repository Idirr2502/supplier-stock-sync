# Adding a supplier

A new supplier is one YAML file in `suppliers/`. No code changes.

## 1. Look at the file

Open a sample catalogue and note: the format (CSV / XLSX / XLS), whether there is a
header row, which column holds the EAN and which holds the stock quantity, and how
the stock is written (`12`, `12,0`, `>10`, a word such as `none`).

## 2. Write `suppliers/<id>.yaml`

The file name must equal `id` (lowercase letters, digits, `_`).

```yaml
id: supplier_k
name: Supplier K            # shown in reports
format: csv                 # csv | xlsx | xls
header_rows: 1              # 0 when the file starts with data
columns:
  ean: EAN                  # header name (case-insensitive) or 0-based index
  stock: Quantity
delimiter: auto             # auto | ";" | "," | "\t" | "|"
encoding: utf-8             # e.g. cp1250 for older Windows exports
sheet: 0                    # XLSX/XLS: worksheet index or name
rules:
  split_multi_ean: false    # true when one cell lists several EANs
  multi_ean_separator: ","
  stock_parse:
    decimal_comma: true     # "12,0" -> 12
    lower_bounds: true      # ">10", "10+" -> 10
    text_values:            # words with a fixed meaning
      none: 0
    fractions: floor        # floor | skip
    negative: zero          # zero | skip
max_age_days: 3             # default from policy.yaml; older -> its products left unchanged
on_missing: zero            # EAN gone since last applied: zero (flagged) | keep last quantity
source:
  type: http                # http | ftp | folder (inbox) | imap (shared mailbox)
  url: "${SUPPLIER_K_URL}"  # secrets come from .env, never from this file
match:                      # how inbox / mailbox files are recognised
  email_from: ["*@supplier-k.example"]
  email_subject: []         # optional extra condition on the subject
  filename_patterns: ["stock_k_*"]
  header_signature: []      # e.g. ["Kod EAN", "Stan"]: all must be in the header
```

Only `id`, `format` and `columns` are required; everything else has the default shown.
How sources and recognition work: [catalogue-intake.md](catalogue-intake.md).
Unknown keys are rejected, so a typo fails loudly instead of being ignored.

## 3. Check it

```bash
uv run pytest tests/test_config.py
```

Every YAML in `suppliers/` is validated by the test suite.
