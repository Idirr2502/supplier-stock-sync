"""Demo only: "the next day" at two suppliers, to show the safety rules at work."""

from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from stocksync.config import load_supplier_config  # noqa: E402
from stocksync.readers.csv_reader import decode_catalogue, detect_delimiter  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--data", type=Path, required=True)
    parser.add_argument("--inbox", type=Path, required=True)
    parser.add_argument("--suppliers", type=Path, default=ROOT / "suppliers")
    args = parser.parse_args()
    args.inbox.mkdir(parents=True, exist_ok=True)

    b_file = args.data / "catalogues/supplier_b/catalogue.csv"
    lines = b_file.read_bytes().splitlines(keepends=True)
    broken = lines[: 1 + (len(lines) - 1) // 10]
    (args.inbox / "stock_b_day2.csv").write_bytes(b"".join(broken))
    print(f"supplier_b: broken export with {len(broken) - 1} of {len(lines) - 1} rows")

    config = load_supplier_config(args.suppliers / "supplier_e.yaml")
    e_file = args.data / "catalogues/supplier_e/catalogue.csv"
    text = decode_catalogue(e_file.read_bytes(), config.encoding)
    delimiter = detect_delimiter(text)
    rows = list(csv.reader(text.splitlines(), delimiter=delimiter))
    manifest = json.loads((args.data / "manifest.json").read_text(encoding="utf-8"))
    shared = {s["ean"] for s in manifest["shared_eans"]}
    with (args.data / "mock_seed.csv").open(encoding="utf-8") as handle:
        in_shop = {row["ean"] for row in csv.DictReader(handle)}
    column, stock = config.columns.ean, config.columns.stock
    assert isinstance(column, int) and isinstance(stock, int)
    candidates = [
        n for n, row in enumerate(rows[1:], start=1)
        if row[column] in in_shop and row[column] not in shared and row[stock].isdigit()
        and int(row[stock]) > 0
    ]  # fmt: skip
    withdrawn = set(candidates[:3])
    kept = [row for n, row in enumerate(rows) if n not in withdrawn]
    with (args.inbox / "stock_e_day2.csv").open("w", newline="", encoding="utf-8") as handle:
        csv.writer(handle, delimiter=delimiter).writerows(kept)
    eans = ", ".join(rows[n][column] for n in sorted(withdrawn))
    print(f"supplier_e: 3 products withdrawn from the offer ({eans})")


if __name__ == "__main__":
    main()
