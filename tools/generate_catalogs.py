"""Generate the synthetic demo data: one catalogue per supplier config + the mock shop."""

from __future__ import annotations

import argparse
import csv
import json
import random
import sys
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from catalogue_writers import Cell, write_grid  # noqa: E402
from stocksync.config import SupplierConfig, load_supplier_configs  # noqa: E402

ITEMS = [
    "Zawias",
    "Uchwyt",
    "Wspornik",
    "Hak",
    "Półka",
    "Prowadnica",
    "Zatrzask",
    "Gałka",
    "Listwa",
]
MATERIALS = ["stal nierdzewna", "mosiądz", "dąb", "buk", "nylon", "aluminium", "cynk", "żeliwo"]
FILLER_HEADERS = [
    "Indeks", "Nazwa", "Kategoria", "Cena netto", "Jednostka", "Waga kg", "Producent", "VAT",
    "Magazyn", "Kolor", "Opak.", "Min. zamówienie", "Czas dostawy", "Kraj", "Szerokość",
    "Wysokość", "Głębokość", "Typ kodu", "Status", "Aktualizacja", "Uwagi", "Seria",
]  # fmt: skip
CATEGORIES = ["okucia", "mocowania", "przechowywanie", "warsztat"]


def product_name(rng: random.Random) -> str:
    size = rng.choice([16, 25, 32, 40, 64, 96])
    return f"{rng.choice(ITEMS)} {size} mm, {rng.choice(MATERIALS)}"


@dataclass
class Item:
    """One product line in a supplier catalogue."""

    ean: str
    quantity: int
    stock_text: str | int | None = None
    ean_text: str | None = None
    in_shop: bool = True


@dataclass
class Generated:
    catalogues: dict[str, list[Item]] = field(default_factory=dict)
    shop: list[tuple[str, int]] = field(default_factory=list)
    manifest: dict[str, object] = field(default_factory=dict)


class Generator:
    def __init__(self, seed: int, scale: float) -> None:
        self.rng = random.Random(seed)
        self.scale = scale
        self.used: set[str] = set()

    def ean(self) -> str:
        while True:
            body = "20" + "".join(self.rng.choice("0123456789") for _ in range(10))
            total = sum(int(d) * (3 if i % 2 else 1) for i, d in enumerate(body))
            ean = body + str((10 - total % 10) % 10)
            if ean not in self.used:
                self.used.add(ean)
                return ean

    def quantity(self) -> int:
        return 0 if self.rng.random() < 0.15 else self.rng.randint(1, 240)

    def items_for(self, config: SupplierConfig) -> list[Item]:
        count = max(5, int(self.rng.randint(120, 320) * self.scale))
        items = [Item(self.ean(), self.quantity()) for _ in range(count)]
        stock_rules = config.rules.stock_parse
        for item in items:
            roll = self.rng.random()
            if config.rules.split_multi_ean and roll < 0.05:
                item.ean_text = f"{item.ean}{config.rules.multi_ean_separator}{self.ean()}"
            elif stock_rules.text_values and roll < 0.08:
                word, value = next(iter(stock_rules.text_values.items()))
                item.quantity, item.stock_text = value, word
            elif stock_rules.lower_bounds and item.quantity >= 100 and roll < 0.12:
                item.quantity = 100
                item.stock_text = ">100"
            elif roll > 0.99:
                item.stock_text = ""
        return items

    def generate(self, configs: dict[str, SupplierConfig]) -> Generated:
        out = Generated()
        for supplier_id, config in configs.items():
            out.catalogues[supplier_id] = self.items_for(config)

        ids = list(out.catalogues)
        shared = []
        for _ in range(2 if len(ids) > 1 else 0):
            first, second = self.rng.sample(ids, 2)
            source = self.rng.choice(out.catalogues[first])
            out.catalogues[second].append(Item(source.ean, self.quantity()))
            shared.append({"ean": source.ean, "suppliers": sorted([first, second])})
        repeated_supplier = self.rng.choice(ids)
        victim = self.rng.choice(out.catalogues[repeated_supplier])
        out.catalogues[repeated_supplier].append(Item(victim.ean, victim.quantity + 5))

        all_items = [item for items in out.catalogues.values() for item in items]
        for item in self.rng.sample(all_items, max(1, len(all_items) // 50)):
            item.in_shop = False
        in_shop = {item.ean: item.quantity for item in all_items if item.in_shop}
        for ean, quantity in in_shop.items():
            current = quantity if self.rng.random() < 0.6 else self.quantity()
            out.shop.append((ean, current))
        own = [(self.ean(), self.rng.randint(0, 30)) for _ in range(int(60 * self.scale) + 1)]
        out.shop.extend(own)
        self.rng.shuffle(out.shop)

        out.manifest = {
            "suppliers": {s: len(items) for s, items in out.catalogues.items()},
            "shop_products": len(out.shop),
            "shop_only_eans": sorted(ean for ean, _ in own),
            "unmatched_eans": sorted(i.ean for i in all_items if not i.in_shop),
            "shared_eans": shared,
            "repeated_in_file": {"supplier": repeated_supplier, "ean": victim.ean},
        }
        return out


def layout_grid(config: SupplierConfig, items: list[Item], rng: random.Random) -> list[list[Cell]]:
    """Place EAN/stock where the config expects them, filler everywhere else."""
    ean_col, stock_col = config.columns.ean, config.columns.stock
    named = {c for c in (ean_col, stock_col) if isinstance(c, str)}
    indices = [c for c in (ean_col, stock_col) if isinstance(c, int)]
    width = max([*indices, len(named) + 1]) + 1 + rng.randint(0, 3)
    free = [i for i in range(width) if i not in indices]
    ean_at = ean_col if isinstance(ean_col, int) else free.pop(rng.randrange(len(free)))
    stock_at = stock_col if isinstance(stock_col, int) else free.pop(rng.randrange(len(free)))

    filler = iter(FILLER_HEADERS * 2)
    header: list[Cell] = []
    for i in range(width):
        if i == ean_at:
            header.append(ean_col if isinstance(ean_col, str) else "EAN")
        elif i == stock_at:
            header.append(stock_col if isinstance(stock_col, str) else "Stan")
        else:
            header.append(next(filler))

    grid: list[list[Cell]] = []
    if config.header_rows:
        grid.extend([["Raport stanów magazynowych"]] * (config.header_rows - 1))
        grid.append(header)
    for n, item in enumerate(items, start=1):
        row: list[Cell] = []
        for i, column in enumerate(header):
            if i == ean_at:
                row.append(item.ean_text or (int(item.ean) if config.format != "csv" else item.ean))
            elif i == stock_at:
                row.append(item.quantity if item.stock_text is None else item.stock_text)
            elif column == "Nazwa":
                row.append(product_name(rng))
            elif column == "Indeks":
                row.append(f"{config.id[-1].upper()}-{n:05d}")
            elif column == "Kategoria":
                row.append(rng.choice(CATEGORIES))
            elif column == "Cena netto":
                row.append(round(rng.uniform(0.5, 180), 2))
            else:
                row.append(rng.randint(0, 99))
        grid.append(row)
    return grid


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, default=ROOT / "demo_data")
    parser.add_argument("--suppliers", type=Path, default=ROOT / "suppliers")
    parser.add_argument("--seed", type=int, default=20260929)
    parser.add_argument("--scale", type=float, default=1.0)
    parser.add_argument(
        "--keep-existing", action="store_true", help="do nothing if demo data already exists"
    )
    args = parser.parse_args()
    if args.keep_existing and (args.out / "manifest.json").exists():
        print(f"demo data already in {args.out}, kept")
        return

    configs = load_supplier_configs(args.suppliers)
    generator = Generator(args.seed, args.scale)
    generated = generator.generate(configs)

    def write_catalogue(supplier_id: str, items: list[Item], path: Path) -> None:
        config = configs[supplier_id]
        path.parent.mkdir(parents=True, exist_ok=True)
        delimiter = config.delimiter if config.delimiter != "auto" else generator.rng.choice(",;")
        grid = layout_grid(config, items, generator.rng)
        write_grid(path, grid, config.format, delimiter=delimiter, encoding=config.encoding)

    for supplier_id, items in generated.catalogues.items():
        folder = args.out / "catalogues" / supplier_id
        for old in folder.glob("catalogue.*"):
            old.unlink()
        write_catalogue(supplier_id, items, folder / f"catalogue.{configs[supplier_id].format}")

    with (args.out / "mock_seed.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["product_id", "ean", "sku", "name", "stock"])
        for n, (ean, stock) in enumerate(generated.shop, start=1001):
            writer.writerow([n, ean, f"SKU-{n}", product_name(generator.rng), stock])
    extras = {"supplier_d": "mail/stock_d_update.csv", "supplier_g": "inbox/stock_g_manual.csv"}
    for supplier_id, relative in extras.items():
        if supplier_id in configs and configs[supplier_id].format == "csv":
            updated = [
                Item(
                    i.ean,
                    max(0, i.quantity - generator.rng.randint(0, 3)),
                    i.stock_text,
                    i.ean_text,
                )
                for i in generated.catalogues[supplier_id]
            ]
            write_catalogue(supplier_id, updated, args.out / "extra" / relative)
    unknown = args.out / "extra" / "inbox" / "cennik_hurtowy.csv"
    unknown.parent.mkdir(parents=True, exist_ok=True)
    unknown.write_text("Nazwa;Cena netto\nWspornik 40 mm;12,50\n", encoding="utf-8")
    generated.manifest["extra"] = sorted(
        p.relative_to(args.out).as_posix() for p in (args.out / "extra").rglob("*") if p.is_file()
    )

    manifest = json.dumps(generated.manifest, indent=2, ensure_ascii=False)
    (args.out / "manifest.json").write_text(manifest + "\n", encoding="utf-8")
    print(f"demo data written to {args.out}")


if __name__ == "__main__":
    main()
