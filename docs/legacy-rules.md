# Legacy pipeline: business rules and known defects

The system this project replaces was a nightly PowerShell + Python job. This document
records what it did, so the new engine can reproduce the rules that matter and fix the
ones that did not. Supplier names are anonymised (`supplier_a` … `supplier_j`).

## Flow

```
supplier sources ──► download folder/<supplier>/ ──► combine ──► ean,stock
                                                          │
            BaseLinker product export (ID, EAN) ──► map EAN → product ID ──► product_id,stock
                                                          │                  + unmatched EANs
                                                          ▼
                                   BaseLinker API: updateInventoryProductsStock
```

A PowerShell orchestrator ran six download scripts (HTTPS links, one FTP account, one
file placed by hand), then three Python steps, and stopped at the first error.

## Per-supplier rules

Column indices are 0-based. They are reproduced one-to-one in `suppliers/*.yaml`.

| Supplier | EAN col | Stock col | Header | Source | Format / quirk |
|---|---:|---:|---|---|---|
| supplier_a | 3 | 1 | no | HTTPS | CSV |
| supplier_b | 0 | 23 | yes | HTTPS | CSV |
| supplier_c | 5 | 6 | yes | HTTPS | XLSX |
| supplier_d | 3 | 7 | yes | HTTPS | CSV |
| supplier_e | 8 | 3 | yes | HTTPS | CSV, several EANs in one cell |
| supplier_f | 0 | 2 | no | FTP (password) | CSV |
| supplier_g | 0 | 3 | yes | HTTPS | CSV |
| supplier_h | 20 | 17 | yes | HTTPS | CSV |
| supplier_i | 2 | 3 | yes | HTTPS | CSV |
| supplier_j | n/a | n/a | n/a | HTTPS | XLS, downloaded but never processed (L2) |

## Global rules

| Rule | Legacy | New engine |
|---|---|---|
| Delimiter | `;` if a semicolon appears anywhere in the file, else `,` | per-supplier `delimiter`, or `auto`: the delimiter giving the most consistent columns (L10) |
| Encoding | UTF-8, undecodable bytes replaced, NUL bytes removed | same, configurable per supplier (`encoding`) |
| Multiple EANs in a cell | hardcoded for one supplier name | `rules.split_multi_ean` in YAML |
| Rows skipped | empty EAN, empty stock, missing columns (written to a text file) | same, plus invalid EAN / unparseable stock; each with a reason code |
| Same EAN from several suppliers | last supplier in config order wins | **summed**, and flagged for a human check |
| Same EAN twice in one file | last row wins | treated as a data error: **lowest** quantity used, rows listed in the report |
| EAN → product ID | from a CSV export; a duplicated EAN keeps the last product | same rule, from the API; duplicates are reported |
| Several EANs → one product | last EAN wins | **highest** quantity (one physical stock is not counted twice), reported |
| Sending | batches of 1000, fixed 0.6 s pause, whole catalogue every night | only changed products; limiter below the documented 100/min, retries with backoff |

## Defects (fixed in the new engine)

| Id | Defect | Effect |
|---|---|---|
| L1 | XLSX header dropped twice (the reader already consumed it, then one more row was skipped) | first product of every XLSX catalogue never updated |
| L2 | one downloaded catalogue had no entry in the config | that supplier's stock never updated |
| L3 | stock converted with a bare `int()` | `12,0`, `>10`, `50+` or a word crashed the **whole** run; negative values were sent as-is |
| L4 | every API payload written to disk, deleted only at the end | stock data and IDs left on disk after a crash |
| L5 | no dry run, no guards | an empty or truncated supplier file silently zeroed stock in the shop |
| L6 | fixed 0.6 s pause between batches (exactly the documented 100 requests/minute, no margin), no retry | a single network hiccup mid-run aborted the update half-way, with no record of what was sent |
| L7 | e-mail report script existed but was never called | nobody was told about failures |
| L8 | API token and FTP password in plain-text config files | secrets in the working copy |
| L9 | numeric XLSX columns became floats when a cell was empty (`…890.0`, `45.0`) | products never matched, and float stock crashed the run (L3) |
| L10 | delimiter guessed from any semicolon in the file, the guess read with strict UTF-8 | a description containing `;` broke a comma file; one bad byte discarded the whole file |
| L11 | several files in a supplier folder read in directory-listing order | "last wins" depended on the file system |
| L12 | EAN cell passed on without validation (`N/A`, text) | noise in the unmatched list |

`docs/parity-report.md` lists the defects that show up in the golden parity data
(L1, L2, L3, L9, L12) with the exact difference in the new engine's output; the
other defects are not part of the golden parity data.
