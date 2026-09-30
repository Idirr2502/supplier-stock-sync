"""Download a supplier catalogue from a link, skipping unchanged files (ETag / Last-Modified)."""

from __future__ import annotations

import json
import time
from collections.abc import Callable, Mapping
from pathlib import Path
from urllib.parse import urlsplit

import httpx

from stocksync.envsubst import MissingVariableError, expand
from stocksync.sources.base import Delivery, FetchOutcome, Source


class ValidatorCache:
    """Remembers ETag / Last-Modified per supplier, so an unchanged file is not downloaded."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._data: dict[str, dict[str, str]] = (
            json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        )

    def headers_for(self, key: str) -> dict[str, str]:
        cached = self._data.get(key, {})
        headers = {}
        if etag := cached.get("etag"):
            headers["If-None-Match"] = etag
        if modified := cached.get("last_modified"):
            headers["If-Modified-Since"] = modified
        return headers

    def remember(self, key: str, response: httpx.Response) -> None:
        entry = {
            name: value
            for name, value in (
                ("etag", response.headers.get("ETag")),
                ("last_modified", response.headers.get("Last-Modified")),
            )
            if value
        }
        self._data[key] = entry
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(self._data, indent=2), encoding="utf-8")


class HttpSource(Source):
    """A supplier's own download link (the URL may contain `${ENV}` secrets)."""

    def __init__(
        self,
        supplier_id: str,
        url_template: str,
        file_format: str,
        cache: ValidatorCache,
        *,
        http: httpx.Client | None = None,
        env: Mapping[str, str] | None = None,
        attempts: int = 3,
        pause_seconds: float = 10.0,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.supplier_id = supplier_id
        self.name = f"http:{supplier_id}"
        self._template = url_template
        self._format = file_format
        self._cache = cache
        self._http = http or httpx.Client(timeout=120.0, follow_redirects=True)
        self._env = env
        self._attempts = attempts
        self._pause = pause_seconds
        self._sleep = sleep

    def fetch(self, staging: Path) -> FetchOutcome:
        outcome = FetchOutcome(source=self.name)
        try:
            url = expand(self._template, self._env)
        except MissingVariableError as exc:
            outcome.error = str(exc)
            return outcome
        host = urlsplit(url).hostname or "unknown"
        target = staging / f"{self.supplier_id}.{self._format}"
        for attempt in range(1, self._attempts + 1):
            try:
                return self._download(url, host, target, outcome)
            except httpx.HTTPError as exc:
                if attempt == self._attempts:
                    outcome.error = f"{host}: {type(exc).__name__}"
                    return outcome
                self._sleep(self._pause * attempt)
        return outcome

    def _download(self, url: str, host: str, target: Path, outcome: FetchOutcome) -> FetchOutcome:
        headers = self._cache.headers_for(self.supplier_id)
        with self._http.stream("GET", url, headers=headers) as response:
            if response.status_code == 304:
                outcome.unchanged_supplier = self.supplier_id
                return outcome
            if response.status_code >= 500:
                response.raise_for_status()
            if response.status_code != 200:
                outcome.error = f"{host}: HTTP {response.status_code}"
                return outcome
            partial = target.with_suffix(target.suffix + ".part")
            with partial.open("wb") as handle:
                for chunk in response.iter_bytes():
                    handle.write(chunk)
            partial.replace(target)
            self._cache.remember(self.supplier_id, response)
        outcome.deliveries.append(
            Delivery(target, target.name, f"http:{host}", supplier_id=self.supplier_id)
        )
        return outcome
