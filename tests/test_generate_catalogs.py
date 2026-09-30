"""The demo data generator: deterministic and readable by the engine for every supplier."""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from pathlib import Path

from stocksync.config import load_supplier_configs
from stocksync.pipeline import aggregate, extract, resolve
from stocksync.product_index import load_product_index_csv

ROOT = Path(__file__).resolve().parents[1]


def generate(out: Path, *extra: str) -> None:
    script = ROOT / "tools" / "generate_catalogs.py"
    subprocess.run(
        [sys.executable, str(script), "--out", str(out), "--scale", "0.2", *extra], check=True
    )


def digest(folder: Path) -> str:
    h = hashlib.sha256()
    for path in sorted(p for p in folder.rglob("*") if p.is_file()):
        h.update(path.relative_to(folder).as_posix().encode())
        h.update(path.read_bytes())
    return h.hexdigest()


def test_generation_is_deterministic(tmp_path: Path) -> None:
    generate(tmp_path / "one")
    generate(tmp_path / "two")
    assert digest(tmp_path / "one") == digest(tmp_path / "two")


def test_engine_reads_every_generated_catalogue(tmp_path: Path) -> None:
    generate(tmp_path)
    manifest = json.loads((tmp_path / "manifest.json").read_text(encoding="utf-8"))
    configs = load_supplier_configs(ROOT / "suppliers")
    results = [
        extract(config, next((tmp_path / "catalogues" / sid).glob("catalogue.*")))
        for sid, config in configs.items()
    ]
    for result in results:
        assert len(result.records) >= 0.9 * manifest["suppliers"][result.supplier_id]

    aggregation = aggregate(results)
    assert sorted(aggregation.shared_eans) == sorted(s["ean"] for s in manifest["shared_eans"])
    (repeated,) = aggregation.repeated_in_supplier
    assert repeated.ean == manifest["repeated_in_file"]["ean"]

    index = load_product_index_csv(tmp_path / "mock_seed.csv")
    resolution = resolve(aggregation, index.by_ean)
    assert set(manifest["unmatched_eans"]) <= {u.ean for u in resolution.unmatched}
    for ean in manifest["shop_only_eans"]:
        assert index.by_ean[ean] not in resolution.targets
