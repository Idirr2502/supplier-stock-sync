"""The command line, end to end, against the mock API in-process."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from mock_api.app import create_app
from mock_api.store import Product, Store
from stocksync import cli
from stocksync.baselinker import BaseLinkerClient
from stocksync.ratelimit import SlidingWindowLimiter
from stocksync.settings import BaseLinkerSettings, Paths, SettingsError, imap_from_env

TOKEN = "cli-test-token"  # pragma: allowlist secret
EANS = [f"20000000002{n:02d}" for n in range(6)]


@pytest.fixture
def shop() -> Store:
    store = Store(inventory_id=3, warehouse_id="bl_9")
    for n, ean in enumerate(EANS, start=1):
        store.products[n] = Product(n, ean, f"SKU-{n}", f"Item {n}", {"bl_9": 1})
    return store


@pytest.fixture
def env(tmp_path: Path, shop: Store, monkeypatch: pytest.MonkeyPatch) -> Path:
    suppliers = tmp_path / "suppliers"
    suppliers.mkdir()
    (suppliers / "alpha.yaml").write_text(
        "id: alpha\nname: Hurtownia Alfa\nformat: csv\ncolumns: {ean: 0, stock: 1}\n"
        "source: {type: folder}\nmatch: {filename_patterns: ['alpha_*']}\n",
        encoding="utf-8",
    )
    policy = tmp_path / "policy.yaml"
    policy.write_text(
        "ingest: {inbox_settle_seconds: 0}\nguards: {max_zeroed_products: 0.9}\n", "utf-8"
    )
    for name, value in {
        "STOCKSYNC_DATA_DIR": str(tmp_path / "data"),
        "STOCKSYNC_SUPPLIERS_DIR": str(suppliers),
        "STOCKSYNC_POLICY": str(policy),
        "BASELINKER_API_URL": "http://testserver/connector.php",
        "BASELINKER_API_TOKEN": TOKEN,
        "BASELINKER_INVENTORY_ID": "3",
        "BASELINKER_WAREHOUSE_ID": "bl_9",
    }.items():
        monkeypatch.setenv(name, value)
    for name in ("SMTP_HOST", "IMAP_HOST"):
        monkeypatch.delenv(name, raising=False)

    http = TestClient(create_app(shop, TOKEN, SlidingWindowLimiter(10_000)))

    def client(self: cli.App, settings: BaseLinkerSettings) -> BaseLinkerClient:
        return BaseLinkerClient(settings.token, settings.url, http=http)

    monkeypatch.setattr(cli.App, "client", client)
    return tmp_path


def drop(env: Path, name: str, rows: dict[int, int]) -> None:
    inbox = env / "data" / "inbox"
    inbox.mkdir(parents=True, exist_ok=True)
    body = "".join(f"{EANS[i]},{q}\n" for i, q in rows.items())
    (inbox / name).write_text("ean,stock\n" + body, encoding="utf-8")


def reports(env: Path) -> list[Path]:
    return sorted((env / "data" / "reports").iterdir())


def test_check_api(env: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["check-api"]) == 0
    assert "OK: inventory 3" in capsys.readouterr().out


def test_dry_run_then_apply(env: Path, shop: Store, capsys: pytest.CaptureFixture[str]) -> None:
    drop(env, "alpha_1.csv", {0: 5, 1: 0, 2: 1, 3: 1, 4: 1, 5: 1})
    assert cli.main(["run"]) == 0
    out = capsys.readouterr().out
    assert "catalogues: 1 new (alpha)" in out and "DRY RUN" in out
    assert shop.stock_updates == 0
    (dry,) = reports(env)
    assert dry.name.endswith("_dry-run")
    assert {p.name for p in dry.iterdir()} >= {"summary.json", "changes.csv", "report.html"}

    assert cli.main(["run", "--apply", "--no-fetch"]) == 0
    assert (shop.products[1].stock["bl_9"], shop.products[2].stock["bl_9"]) == (5, 0)
    (applied,) = [p for p in reports(env) if "dry-run" not in p.name]
    summary = json.loads((applied / "summary.json").read_text("utf-8"))
    assert summary["sent"]["counter"] == 2
    assert "report e-mail: SMTP_HOST not set" in capsys.readouterr().out


def test_unrecognised_file_gives_exit_code_3(env: Path) -> None:
    drop(env, "alpha_1.csv", {0: 5})
    drop(env, "price_list.csv", {0: 1})
    assert cli.main(["run", "--apply"]) == 3
    assert (reports(env)[-1] / "sprawy.xlsx").exists()


def test_guard_violation_gives_exit_code_4(env: Path, shop: Store) -> None:
    for product in shop.products.values():
        product.stock["bl_9"] = 5
    drop(env, "alpha_1.csv", {i: 0 for i in range(6)})
    assert cli.main(["run", "--apply"]) == 4
    assert shop.stock_updates == 0


def test_fetch(env: Path, capsys: pytest.CaptureFixture[str]) -> None:
    drop(env, "alpha_1.csv", {0: 1})
    assert cli.main(["fetch"]) == 0
    assert "accepted   alpha" in capsys.readouterr().out


def test_configuration_error_gives_exit_code_2(
    env: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("BASELINKER_API_TOKEN")
    assert cli.main(["run"]) == 2
    assert "BASELINKER_API_TOKEN" in capsys.readouterr().err


def test_paths_and_mailbox_settings() -> None:
    paths = Paths.from_env({})
    assert (paths.data, paths.suppliers) == (Path("data"), Path("suppliers"))
    assert imap_from_env({}) is None
    settings = imap_from_env({"IMAP_HOST": "h", "IMAP_USER": "u", "IMAP_PASSWORD": "p",
                              "IMAP_SSL": "false"})  # fmt: skip
    assert settings is not None and (settings.port, settings.ssl) == (143, False)
    with pytest.raises(SettingsError, match="IMAP_PASSWORD"):
        imap_from_env({"IMAP_HOST": "h", "IMAP_USER": "u"})
