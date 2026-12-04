"""Offline fixture transport.

Replays recorded-shaped CoinMarketCap responses from the ``fixtures/``
directory so the server, the demo agent and the test-suite all run with
**no API key and no network**.  Fixtures keep the real API envelope shape
(``status`` + ``data``) and the transport honours the same ``limit`` /
``symbol`` parameters the live API would, so behaviour in fixture mode is
representative — only the numbers are samples.

Fixture files are *samples modelled on the public API schema*, not scraped
production data; see ``fixtures/README.md``.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .client import TransportResponse
from .errors import FixtureNotFoundError

# API path -> fixture file, relative to the fixtures directory.
FIXTURE_FILES: dict[str, str] = {
    "/v1/cryptocurrency/quotes/latest": "quotes_latest.json",
    "/v1/cryptocurrency/listings/new": "listings_new.json",
    "/v1/cryptocurrency/trending/latest": "trending_latest.json",
    "/v1/cryptocurrency/trending/gainers-losers": "gainers_losers.json",
    "/v1/global-metrics/quotes/latest": "global_metrics.json",
    "/v3/fear-and-greed/latest": "fear_and_greed_latest.json",
    "/v3/fear-and-greed/historical": "fear_and_greed_historical.json",
}


def default_fixtures_dir() -> Path:
    """Locate the bundled ``fixtures/`` directory from the package path."""
    # src/cmc_market_mcp/fixtures.py -> repo root is three levels up.
    return Path(__file__).resolve().parents[2] / "fixtures"


class FixtureTransport:
    """A :data:`~cmc_market_mcp.client.Transport` that serves fixtures."""

    def __init__(self, fixtures_dir: Path | None = None) -> None:
        self._dir = Path(fixtures_dir) if fixtures_dir else default_fixtures_dir()
        self._loaded: dict[str, dict[str, Any]] = {}

    def _load(self, path: str) -> dict[str, Any]:
        if path not in self._loaded:
            filename = FIXTURE_FILES.get(path)
            if filename is None:
                raise FixtureNotFoundError(
                    f"no fixture recorded for endpoint {path}"
                )
            file_path = self._dir / filename
            if not file_path.exists():
                raise FixtureNotFoundError(
                    f"fixture file missing: {file_path}"
                )
            self._loaded[path] = json.loads(file_path.read_text(encoding="utf-8"))
        return self._loaded[path]

    def __call__(
        self,
        method: str,
        url: str,
        params: dict[str, Any],
        headers: dict[str, str],
    ) -> TransportResponse:
        from .client import BASE_URL

        path = url[len(BASE_URL):] if url.startswith(BASE_URL) else url
        payload = json.loads(json.dumps(self._load(path)))  # deep copy
        data = payload.get("data")

        limit = params.get("limit")
        if isinstance(data, list) and limit is not None:
            payload["data"] = data[: int(limit)]
        elif path.endswith("gainers-losers") and isinstance(data, dict) and limit is not None:
            for key in ("gainers", "losers"):
                if isinstance(data.get(key), list):
                    data[key] = data[key][: int(limit)]
        elif path.endswith("quotes/latest") and isinstance(data, dict):
            symbols = str(params.get("symbol", "")).split(",")
            wanted = {s.strip().upper() for s in symbols if s.strip()}
            if wanted:
                payload["data"] = {
                    sym: rows for sym, rows in data.items() if sym.upper() in wanted
                }
        elif path.endswith("fear-and-greed/historical") and isinstance(data, dict):
            rows = data.get("data")
            if isinstance(rows, list) and limit is not None:
                data["data"] = rows[: int(limit)]

        body = json.dumps(payload).encode("utf-8")
        return TransportResponse(status=200, headers={}, body=body)
