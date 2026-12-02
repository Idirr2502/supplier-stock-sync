"""The service loop and log redaction."""

from __future__ import annotations

import datetime as dt
import io
import json
import threading
import time
from collections.abc import Iterator

import pytest

from stocksync import logs
from stocksync.policy import ServicePolicy
from stocksync.service import ServiceActions, next_run_time, serve

FAKE_PASSWORD = "hunter2hunter2"  # pragma: allowlist secret


def at(hour: int, minute: int = 0, day: int = 30) -> dt.datetime:
    return dt.datetime(2026, 9, day, hour, minute).astimezone()


def test_next_run_time_today_or_tomorrow() -> None:
    assert next_run_time(at(0, 30), ["01:00"]) == at(1)
    assert next_run_time(at(1, 0), ["01:00"]) == at(1) + dt.timedelta(days=1)
    assert next_run_time(at(13), ["01:00", "14:30"]) == at(14, 30)


@pytest.fixture
def warsaw(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Local time pinned to a zone with daylight saving time."""
    monkeypatch.setenv("TZ", "Europe/Warsaw")
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


@pytest.mark.usefixtures("warsaw")
def test_next_run_time_across_the_autumn_clock_change() -> None:
    before = dt.datetime(2026, 10, 24, 23, 0).astimezone()
    first = next_run_time(before, ["01:00"])
    second = next_run_time(first, ["01:00"])
    assert first.isoformat() == "2026-10-25T01:00:00+02:00"
    assert second.isoformat() == "2026-10-26T01:00:00+01:00"


@pytest.mark.usefixtures("warsaw")
def test_service_times_follow_the_offset_of_their_own_date() -> None:
    assert at(1).utcoffset() == dt.timedelta(hours=2)


class FakeClock:
    """Time only moves when the service waits (or a run takes time)."""

    def __init__(self, start: dt.datetime, stop: threading.Event, until: dt.datetime) -> None:
        self.now = start
        self.stop = stop
        self.until = until

    def __call__(self) -> dt.datetime:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += dt.timedelta(seconds=seconds)
        if self.now >= self.until:
            self.stop.set()


class FakeStop(threading.Event):
    clock: FakeClock

    def wait(self, timeout: float | None = None) -> bool:
        self.clock.advance(timeout or 0)
        return self.is_set()


def test_schedule_polling_and_new_files() -> None:
    stop = FakeStop()
    clock = FakeClock(at(0, 50), stop, until=at(1, 31))
    stop.clock = clock
    events: list[tuple[str, dt.datetime]] = []
    new_files = iter([0, 1, 0, 0, 0, 0, 0, 0, 0])

    def full_run() -> None:
        events.append(("full", clock()))
        clock.advance(20 * 60)

    actions = ServiceActions(
        full_run=full_run,
        poll=lambda: events.append(("poll", clock())) or next(new_files, 0),  # type: ignore[func-returns-value]
        run_archive=lambda: events.append(("archive", clock())),
    )
    serve(actions, ServicePolicy(run_at=["01:00"], poll_minutes=5), stop=stop, now=clock)

    kinds = [kind for kind, _ in events]
    assert kinds[:4] == ["poll", "poll", "archive", "full"]
    assert events[3] == ("full", at(1))
    assert not any(kind == "poll" and at(1) <= t < at(1, 20) for kind, t in events)


def test_a_failing_run_does_not_stop_the_service() -> None:
    stop = FakeStop()
    clock = FakeClock(at(0, 59), stop, until=at(1, 16))
    stop.clock = clock
    calls: list[str] = []

    def boom() -> None:
        calls.append("full")
        raise RuntimeError("unexpected")

    actions = ServiceActions(
        full_run=boom, poll=lambda: calls.append("poll") or 0, run_archive=lambda: None
    )  # type: ignore[func-returns-value]
    serve(actions, ServicePolicy(run_at=["01:00"], poll_minutes=5), stop=stop, now=clock)
    assert calls.count("full") == 1
    assert calls.count("poll") >= 3


def test_secrets_never_reach_the_log() -> None:
    stream = io.StringIO()
    env = {
        "BASELINKER_API_TOKEN": "1-23-SECRETTOKEN",
        "SUPPLIER_A_URL": "https://files.example/abc123secret/stock.csv",
        "SUPPLIER_F_FTP_PASSWORD": FAKE_PASSWORD,
        "BASELINKER_API_URL": "http://mock-api:8000/connector.php",
    }
    logs.configure(logs.secrets_from_env(env), stream=stream)
    logs.get_logger().error(
        "boom",
        error="GET https://files.example/abc123secret/stock.csv failed, token 1-23-SECRETTOKEN",
        details={"password": FAKE_PASSWORD},
        api="http://mock-api:8000/connector.php",
    )
    line = json.loads(stream.getvalue())
    assert "SECRETTOKEN" not in stream.getvalue()
    assert "abc123secret" not in stream.getvalue()
    assert "hunter2" not in stream.getvalue()
    assert line["api"] == "http://mock-api:8000/connector.php"
    assert line["error"] == "GET *** failed, token ***"
