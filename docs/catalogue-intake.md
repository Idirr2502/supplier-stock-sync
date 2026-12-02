# Catalogue intake: how supplier files get in

`stocksync fetch` asks every source once, recognises each file and archives it.

```mermaid
flowchart LR
    L[supplier links<br/>HTTP] --> D{recognise<br/>supplier}
    F[FTP accounts] --> D
    M[shared mailbox<br/>IMAP] --> D
    I[inbox/ folder<br/>files dropped by staff] --> D
    D -->|known| A[archive/&lt;supplier&gt;/]
    D -->|unknown or ambiguous| R[rejected/ + reason]
```

## Sources

| Source | Configured in | Secrets |
|---|---|---|
| Download link | `source: {type: http, url: "${SUPPLIER_X_URL}"}` in the supplier YAML | the whole URL lives in `.env` (links often carry tokens) |
| FTP / FTPS | `source: {type: ftp, url: "ftp://${SUPPLIER_X_FTP_HOST}/file.csv"}` | `SUPPLIER_X_FTP_USER`, `SUPPLIER_X_FTP_PASSWORD` in `.env` |
| Shared mailbox | `IMAP_HOST`, `IMAP_USER`, `IMAP_PASSWORD` (+ `IMAP_PORT`, `IMAP_SSL`, `IMAP_FOLDER`) | `.env` |
| Inbox folder | always on: `<data dir>/inbox/` | n/a |

- **Links** send `If-None-Match` / `If-Modified-Since`, so an unchanged file is not
  downloaded again: the server answers 304 and the current file counts as confirmed.
  Three attempts with pauses; logs show only the host, never the path or query.
- **Mailbox**: unread messages are scanned, catalogue attachments (`.csv`, `.xlsx`,
  `.xls`) are collected, and the message is marked as read only after its files are
  saved. A message without a catalogue attachment is noted in the output.
- **Inbox**: a file is read only after it has not changed for
  `ingest.inbox_settle_seconds` (policy, default 10 s), so a file that is still being
  copied is never read half-written.
- A broken source (wrong password, server down, missing variable) is reported and
  **does not stop the others**.

## Recognising the supplier

A file from a supplier's own link or FTP account belongs to that supplier. Anything
from the mailbox or the inbox is matched against the `match:` section of every
supplier YAML, in this order:

1. **e-mail sender** (`email_from`), optionally narrowed by **subject** (`email_subject`);
2. **file name** (`filename_patterns`);
3. **header row** (`header_signature`: all listed column names present).

Only suppliers whose `format` matches the file extension are considered. If two
suppliers match, the file is **not guessed**: it goes to `rejected/` as ambiguous, like an
unknown file, with the reason next to it (`<file>.json`).

## Archive and freshness

- `archive/<supplier>/<time>_<name>` plus a `.json` with origin, checksum and times.
  Past files are deleted after `retention.archive_days` (default 7); the newest
  catalogue of each supplier is always kept.
- A file identical to the newest one from the same kind of source (link, FTP, mailbox,
  inbox) is not stored again; it confirms that file. A return to an earlier file is a
  new catalogue, so a fixed export replaces a broken one.
- A run uses the **newest** catalogue of each supplier. Its age is the time it was last
  *confirmed* by its source, so a supplier whose stock did not change is not stale.
- A link that keeps serving an old file cannot override a fresher file the supplier
  sent by e-mail: the link's copy only confirms the link's own newest file.
