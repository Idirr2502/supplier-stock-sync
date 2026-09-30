"""Build the synthetic supplier catalogues used by the parity tests."""

from __future__ import annotations

import csv
import json
import random
from dataclasses import dataclass, field
from pathlib import Path

from catalogue_writers import write_grid

SEED = 20260929
OUT = Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "parity"
BASE_ROWS = 8

ITEMS = ["Hinge", "Bracket", "Hook", "Shelf pin", "Clamp", "Handle", "Castor", "Latch", "Rail"]
MATERIALS = ["steel", "oak", "brass", "nylon", "zinc", "beech", "aluminium"]
CATEGORIES = ["fittings", "fixings", "storage", "workshop"]
FILLER_COLUMNS = [
    "sku", "name", "category", "price_net", "unit", "weight_kg", "brand", "vat", "warehouse",
    "colour", "pack_qty", "min_order", "lead_time_days", "country", "width_mm", "height_mm",
    "depth_mm", "barcode_type", "status", "updated", "note", "series", "line", "group", "tag",
]  # fmt: skip

rng = random.Random(SEED)
_used_eans: set[str] = set()


def gtin_check_digit(body: str) -> str:
    """GS1 check digit for a 12-digit body."""
    total = sum(int(d) * (3 if i % 2 else 1) for i, d in enumerate(body))
    return str((10 - total % 10) % 10)


def new_ean() -> str:
    """A unique, checksum-valid EAN-13 in the internal-use prefix 20."""
    while True:
        body = "20" + "".join(rng.choice("0123456789") for _ in range(10))
        ean = body + gtin_check_digit(body)
        if ean not in _used_eans:
            _used_eans.add(ean)
            return ean


def filler(column: str, supplier: str, n: int) -> str | float | int:
    """A plausible value for a non-essential column."""
    match column:
        case "sku":
            return f"{supplier[-1].upper()}-{n:04d}"
        case "name":
            return f"{rng.choice(ITEMS)} {rng.choice(MATERIALS)} {rng.choice([20, 35, 50, 80])}mm"
        case "category":
            return rng.choice(CATEGORIES)
        case "price_net":
            return round(rng.uniform(0.5, 90), 2)
        case "brand":
            return f"Brand {rng.randint(1, 9):02d}"
        case _:
            return rng.randint(0, 99)


@dataclass
class Row:
    """One catalogue row: EAN and stock cells as written, plus the intended outcome."""

    ean: str | int | None
    stock: str | int | None
    expect: list[tuple[str, int]] = field(default_factory=list)
    skip: str | None = None
    width: int | None = None
    name: str | None = None


@dataclass
class Layout:
    """Physical layout of one supplier file (must agree with suppliers/<id>.yaml)."""

    supplier: str
    fmt: str
    ean_col: int
    stock_col: int
    width: int
    header: bool = True
    delimiter: str = ","
    encoding: str = "utf-8"
    rows: list[Row] = field(default_factory=list)


def ok(qty: int, *, stock: str | int | None = None) -> Row:
    """An ordinary row with a fresh EAN."""
    ean = new_ean()
    return Row(ean, qty if stock is None else stock, expect=[(ean, qty)])


def base_rows() -> list[Row]:
    return [ok(rng.randint(0, 60)) for _ in range(BASE_ROWS)]


SHARED_EAN = new_ean()


def layouts() -> list[Layout]:
    e1, e2, e3, e4, e5 = (new_ean() for _ in range(5))
    dup = new_ean()
    return [
        Layout("supplier_a", "csv", 3, 1, 6, header=False, rows=[
            *base_rows(),
            Row(new_ean(), "", skip="empty_stock"),
            Row("", 5, skip="empty_ean"),
        ]),
        Layout("supplier_b", "csv", 0, 23, 26, delimiter=";", rows=[
            *base_rows(),
            ok(12, stock="12,0"),
            ok(3, stock="3,5"),
            Row(new_ean(), 4, skip="missing_columns", width=5),
        ]),
        Layout("supplier_c", "xlsx", 5, 6, 9, rows=[
            *[Row(int(r.ean), r.stock, r.expect) for r in base_rows() if isinstance(r.ean, str)],
            Row(int(new_ean()), None, skip="empty_stock"),
            Row(None, 7, skip="empty_ean"),
        ]),
        Layout("supplier_d", "csv", 3, 7, 9, rows=[
            *base_rows(),
            ok(10, stock=">10"),
            ok(50, stock="50+"),
        ]),
        Layout("supplier_e", "csv", 8, 3, 10, delimiter=";", rows=[
            *base_rows(),
            Row(f"{e1},{e2}", 6, expect=[(e1, 6), (e2, 6)]),
            Row(f"{e3}, {e4} ,{e5}", 2, expect=[(e3, 2), (e4, 2), (e5, 2)]),
            Row(SHARED_EAN, 4, expect=[(SHARED_EAN, 4)]),
        ]),
        Layout("supplier_f", "csv", 0, 2, 4, header=False, rows=[
            *base_rows(),
            Row(ean := new_ean(), 9, expect=[(ean, 9)], name="Latch\0 zinc 20mm"),
        ]),
        Layout("supplier_g", "csv", 0, 3, 5, delimiter=";", rows=[
            *base_rows(),
            Row(dup, 2, expect=[(dup, 2)]),
            Row(dup, 3, expect=[(dup, 3)]),
            Row(SHARED_EAN, 6, expect=[(SHARED_EAN, 6)]),
        ]),
        Layout("supplier_h", "csv", 20, 17, 22, rows=[
            *base_rows(),
            ok(0, stock="-2"),
            Row("N/A", 5, skip="invalid_ean"),
        ]),
        Layout("supplier_i", "csv", 2, 3, 6, encoding="utf-8-sig", rows=[
            *base_rows(),
            Row(f"  {(ean := new_ean())} ", 8, expect=[(ean, 8)]),
            ok(0, stock="brak"),
        ]),
        Layout("supplier_j", "xls", 1, 4, 6, rows=base_rows()),
    ]  # fmt: skip


def header_for(layout: Layout) -> list[str]:
    names = iter(FILLER_COLUMNS)
    return [
        "ean" if i == layout.ean_col else "stock" if i == layout.stock_col else next(names)
        for i in range(layout.width)
    ]


def cells_for(layout: Layout, row: Row, n: int) -> list[str | float | int | None]:
    header = header_for(layout)
    cells: list[str | float | int | None] = []
    for i, column in enumerate(header):
        if i == layout.ean_col:
            cells.append(row.ean)
        elif i == layout.stock_col:
            cells.append(row.stock)
        elif column == "name" and row.name is not None:
            cells.append(row.name)
        else:
            cells.append(filler(column, layout.supplier, n))
    return cells[: row.width] if row.width else cells


def grid_for(layout: Layout) -> list[list[str | float | int | None]]:
    rows = [cells_for(layout, row, n) for n, row in enumerate(layout.rows, start=1)]
    return [list(header_for(layout)), *rows] if layout.header or layout.fmt != "csv" else rows


def write_product_index(all_layouts: list[Layout], path: Path) -> dict[str, str]:
    """Synthetic BaseLinker export: product_id, ean, name."""
    eans = [ean for layout in all_layouts for row in layout.rows for ean, _ in row.expect]
    eans = list(dict.fromkeys(eans))
    unlisted = set(rng.sample(eans, 3))
    listed = [e for e in eans if e not in unlisted] + [new_ean(), new_ean()]
    rng.shuffle(listed)
    rows = [(str(100001 + i), ean) for i, ean in enumerate(listed)]
    rows.append((str(100001 + len(rows)), rows[0][1]))
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(["product_id", "ean", "name"])
        for product_id, ean in rows:
            writer.writerow([product_id, ean, filler("name", "x", 0)])
    return {"unlisted": sorted(unlisted), "duplicate": rows[0][1]}  # type: ignore[dict-item]


def main() -> None:
    all_layouts = layouts()
    expected: dict[str, object] = {}
    for layout in all_layouts:
        folder = OUT / layout.supplier
        folder.mkdir(parents=True, exist_ok=True)
        for old in folder.iterdir():
            old.unlink()
        path = folder / f"catalogue.{layout.fmt}"
        write_grid(
            path, grid_for(layout), layout.fmt, delimiter=layout.delimiter, encoding=layout.encoding
        )
        first_data_row = 2 if layout.header else 1
        expected[layout.supplier] = {
            "records": [[e, q] for row in layout.rows for e, q in row.expect],
            "skipped": [
                [first_data_row + i, row.skip] for i, row in enumerate(layout.rows) if row.skip
            ],
        }
    expected["_product_index"] = write_product_index(all_layouts, OUT / "product_index.csv")
    expected["_shared_ean"] = SHARED_EAN
    (OUT / "expected.json").write_text(json.dumps(expected, indent=2) + "\n", encoding="utf-8")
    print(f"fixtures written to {OUT}")


if __name__ == "__main__":
    main()
