"""Old run artefacts are cleaned up; the log file rotates and is redacted."""

from __future__ import annotations

import datetime as dt
import io
import json
import os
from logging.handlers import TimedRotatingFileHandler
from pathlib import Path

import structlog

from stocksync import logs
from stocksync.catalogues import CatalogueStore
from stocksync.policy import RetentionPolicy
from stocksync.retention import clean
from stocksync.sources.base import Delivery

NOW = dt.datetime(2026, 9, 30, 1, 0).astimezone()


def age(path: Path, days: float) -> None:
    stamp = (NOW - dt.timedelta(days=days)).timestamp()
    os.utime(path, (stamp, stamp))


def test_clean_removes_only_what_is_older_than_the_limits(tmp_path: Path) -> None:
    store = CatalogueStore(tmp_path)
    for name, days in [("old_run", 8), ("recent_run", 2)]:
        folder = tmp_path / "reports" / name
        folder.mkdir(parents=True)
        (folder / "summary.json").write_text("{}", encoding="utf-8")
        age(folder, days)
    for name, days in [("old.csv", 9), ("old.csv.json", 9), ("new.csv", 1)]:
        path = store.rejected / name
        path.write_text("x", encoding="utf-8")
        age(path, days)
    for n, days in enumerate([20, 10, 1]):
        path = store.staging / f"c{n}.csv"
        path.write_text(f"v{n}", encoding="utf-8")
        store.accept(Delivery(path, path.name, "t"), "alpha", NOW - dt.timedelta(days=days))
    stale_only = store.staging / "s.csv"
    stale_only.write_text("only", encoding="utf-8")
    store.accept(Delivery(stale_only, "s.csv", "t"), "beta", NOW - dt.timedelta(days=40))

    cleaned = clean(store, ["alpha", "beta"], RetentionPolicy(), NOW)

    assert (cleaned.reports, cleaned.rejected, cleaned.archived) == (1, 1, 2)
    assert [p.name for p in (tmp_path / "reports").iterdir()] == ["recent_run"]
    assert sorted(p.name for p in store.rejected.iterdir()) == ["new.csv"]
    assert [s.path.read_text("utf-8") for s in store.history("alpha")] == ["v2"]
    assert [s.path.read_text("utf-8") for s in store.history("beta")] == ["only"]


def test_log_file_is_written_redacted_and_rotated(tmp_path: Path) -> None:
    logs.configure(["s3cr3t-token"], stream=io.StringIO(), log_dir=tmp_path / "logs", keep_days=7)
    logs.get_logger().info("run.start", detail="token s3cr3t-token")
    content = (tmp_path / "logs" / "stocksync.log").read_text(encoding="utf-8")
    line = json.loads(content.splitlines()[0])
    assert line["event"] == "run.start"
    assert line["detail"] == "token ***"

    factory = structlog.get_config()["logger_factory"]
    handler = factory._file._file
    assert isinstance(handler, TimedRotatingFileHandler)
    assert (handler.when, handler.backupCount) == ("MIDNIGHT", 7)
