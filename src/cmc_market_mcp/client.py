"""CoinMarketCap Pro API client.

Design notes
------------
* **Transport is pluggable.**  The client talks to a ``Transport`` callable,
  so production uses :class:`UrllibTransport` (stdlib ``urllib`` — zero
  third-party dependencies) while tests and the offline demo use
  :class:`~cmc_market_mcp.fixtures.FixtureTransport`, which replays
  recorded-shaped responses.  Nothing else in the codebase knows which
  transport is underneath.
* **Retries with backoff.**  HTTP 429 and 5xx responses and network errors
  are retried up to ``max_retries`` times with exponential backoff plus
  jitter; a ``Retry-After`` header on a 429 is honoured.
* **Caching.**  Successful GETs are cached per (path, params) with a
  per-endpoint TTL — see ``DEFAULT_TTLS``.
* **Credit awareness.**  CMC charges per call; the running total is kept on
  :attr:`CMCClient.credits_used` and surfaced in every tool result so an
  agent (or a judge) can see exactly what a question cost.
"""

from __future__ import annotations

import gzip
import json
import random
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Callable

from .cache import TTLCache
from .errors import (
    AuthenticationError,
    BadRequestError,
    CMCError,
    MissingApiKeyError,
    NetworkError,
    RateLimitError,
    ServerError,
)

BASE_URL = "https://pro-api.coinmarketcap.com"
API_KEY_HEADER = "X-CMC_PRO_API_KEY"

# Per-endpoint cache TTLs (seconds).  Prices move fast; listings and the
# Fear & Greed index (updated once a day by CMC) barely move at all.
DEFAULT_TTLS: dict[str, float] = {
    "/v1/cryptocurrency/quotes/latest": 60.0,
    "/v1/cryptocurrency/listings/new": 300.0,
    "/v1/cryptocurrency/trending/latest": 300.0,
    "/v1/cryptocurrency/trending/gainers-losers": 300.0,
    "/v1/global-metrics/quotes/latest": 300.0,
    "/v3/fear-and-greed/latest": 1800.0,
    "/v3/fear-and-greed/historical": 1800.0,
}
DEFAULT_TTL = 60.0


@dataclass
class TransportResponse:
    """A raw HTTP response as returned by a transport callable."""

    status: int
    headers: dict[str, str] = field(default_factory=dict)
    body: bytes = b""


# (method, url, query_params, headers) -> TransportResponse
Transport = Callable[[str, str, dict[str, Any], dict[str, str]], TransportResponse]


class UrllibTransport:
    """Production transport built on the Python standard library only."""

    def __init__(self, timeout: float = 20.0) -> None:
        self.timeout = timeout

    def __call__(
        self,
        method: str,
        url: str,
        params: dict[str, Any],
        headers: dict[str, str],
    ) -> TransportResponse:
        query = urllib.parse.urlencode(
            {k: v for k, v in params.items() if v is not None}, doseq=True
        )
        full_url = f"{url}?{query}" if query else url
        request = urllib.request.Request(full_url, method=method)
        for name, value in headers.items():
            request.add_header(name, value)
        request.add_header("Accept", "application/json")
        request.add_header("Accept-Encoding", "gzip")
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as resp:
                body = resp.read()
                if resp.headers.get("Content-Encoding") == "gzip":
                    body = gzip.decompress(body)
                return TransportResponse(
                    status=resp.status,
                    headers={k: v for k, v in resp.headers.items()},
                    body=body,
                )
        except urllib.error.HTTPError as exc:  # non-2xx still carries a body
            body = exc.read() if exc.fp is not None else b""
            if exc.headers and exc.headers.get("Content-Encoding") == "gzip" and body:
                try:
                    body = gzip.decompress(body)
                except OSError:
                    pass
            return TransportResponse(
                status=exc.code,
                headers={k: v for k, v in (exc.headers.items() if exc.headers else [])},
                body=body,
            )
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise NetworkError(f"request to {url} failed: {exc}") from exc


def _parse_envelope(response: TransportResponse) -> dict[str, Any]:
    """Decode a CMC response body and translate errors into exceptions."""
    try:
        payload = json.loads(response.body.decode("utf-8")) if response.body else {}
    except (ValueError, UnicodeDecodeError) as exc:
        raise ServerError(
            f"undecodable response body (HTTP {response.status})",
            http_status=response.status,
        ) from exc

    status_block = payload.get("status") or {}
    error_code = status_block.get("error_code") or 0
    if isinstance(error_code, str):
        try:
            error_code = int(error_code)
        except ValueError:
            pass
    error_message = status_block.get("error_message")

    if response.status == 200 and not error_code:
        return payload

    message = error_message or f"CoinMarketCap API error (HTTP {response.status})"
    if response.status in (401, 403):
        raise AuthenticationError(
            message, http_status=response.status, error_code=error_code or None
        )
    if response.status == 429:
        retry_after = None
        raw = response.headers.get("Retry-After") or response.headers.get("retry-after")
        if raw:
            try:
                retry_after = float(raw)
            except ValueError:
                retry_after = None
        raise RateLimitError(
            message,
            http_status=429,
            error_code=error_code or None,
            retry_after=retry_after,
        )
    if response.status == 400:
        raise BadRequestError(
            message, http_status=400, error_code=error_code or None
        )
    if response.status >= 500:
        raise ServerError(
            message, http_status=response.status, error_code=error_code or None
        )
    raise CMCError(message, http_status=response.status, error_code=error_code or None)


class CMCClient:
    """Thin, resilient wrapper around the CoinMarketCap Pro API."""

    def __init__(
        self,
        api_key: str | None = None,
        *,
        transport: Transport | None = None,
        cache: TTLCache | None = None,
        base_url: str = BASE_URL,
        max_retries: int = 3,
        backoff_base: float = 0.5,
        sleeper: Callable[[float], None] = time.sleep,
        jitter: Callable[[float, float], float] = random.uniform,
    ) -> None:
        self._api_key = api_key
        self._transport = transport or UrllibTransport()
        self._cache = cache if cache is not None else TTLCache()
        self._base_url = base_url.rstrip("/")
        self._max_retries = max(1, max_retries)
        self._backoff_base = backoff_base
        self._sleeper = sleeper
        self._jitter = jitter
        self.credits_used = 0
        self.live = transport is None or isinstance(transport, UrllibTransport)

    # -- core request path -------------------------------------------------

    def _get(self, path: str, params: dict[str, Any], ttl: float | None = None) -> Any:
        """GET ``path`` and return the envelope's ``data`` payload."""
        if self.live and not self._api_key:
            raise MissingApiKeyError(
                "CMC_API_KEY is not set. Export it or put it in a .env file "
                "(see .env.example), or run the server with --fixtures."
            )
        cache_key = path + "?" + urllib.parse.urlencode(
            sorted((k, str(v)) for k, v in params.items() if v is not None)
        )
        cached = self._cache.get(cache_key)
        if cached is not None:
            return cached

        headers = {}
        if self._api_key:
            headers[API_KEY_HEADER] = self._api_key

        last_error: CMCError | None = None
        for attempt in range(self._max_retries):
            try:
                response = self._transport(
                    "GET", self._base_url + path, params, headers
                )
                payload = _parse_envelope(response)
            except (RateLimitError, ServerError, NetworkError) as exc:
                last_error = exc
                if attempt + 1 >= self._max_retries:
                    raise
                delay = self._backoff_base * (2**attempt) + self._jitter(0, 0.25)
                if isinstance(exc, RateLimitError) and exc.retry_after:
                    delay = max(delay, exc.retry_after)
                self._sleeper(delay)
                continue
            status_block = payload.get("status") or {}
            credit_count = status_block.get("credit_count")
            if isinstance(credit_count, (int, float)):
                self.credits_used += int(credit_count)
            data = payload.get("data")
            self._cache.set(
                cache_key, data, ttl if ttl is not None else DEFAULT_TTLS.get(path, DEFAULT_TTL)
            )
            return data
        assert last_error is not None  # pragma: no cover
        raise last_error

    # -- endpoint methods --------------------------------------------------

    def quotes_latest(self, symbols: list[str], convert: str = "USD") -> Any:
        """Latest price quotes for one or more symbols."""
        return self._get(
            "/v1/cryptocurrency/quotes/latest",
            {"symbol": ",".join(symbols), "convert": convert},
        )

    def listings_new(self, limit: int = 10, convert: str = "USD") -> Any:
        """Most recently listed cryptocurrencies."""
        return self._get(
            "/v1/cryptocurrency/listings/new",
            {"limit": limit, "convert": convert, "sort_dir": "desc"},
        )

    def trending_latest(self, limit: int = 10, convert: str = "USD") -> Any:
        """Coins trending on CoinMarketCap right now."""
        return self._get(
            "/v1/cryptocurrency/trending/latest",
            {"limit": limit, "convert": convert},
        )

    def gainers_losers(
        self, limit: int = 10, time_period: str = "24h", convert: str = "USD"
    ) -> Any:
        """Top gainers and losers over ``time_period`` (1h, 24h, 7d, 30d)."""
        return self._get(
            "/v1/cryptocurrency/trending/gainers-losers",
            {
                "limit": limit,
                "time_period": time_period,
                "convert": convert,
                "sort_dir": "desc",
            },
        )

    def global_metrics(self, convert: str = "USD") -> Any:
        """Aggregate market metrics: total cap, BTC/ETH dominance, etc."""
        return self._get(
            "/v1/global-metrics/quotes/latest", {"convert": convert}
        )

    def fear_and_greed_latest(self) -> Any:
        """The current CMC Fear & Greed index value (0-100)."""
        return self._get("/v3/fear-and-greed/latest", {})

    def fear_and_greed_history(self, limit: int = 7) -> Any:
        """Recent daily Fear & Greed values, newest first."""
        return self._get("/v3/fear-and-greed/historical", {"limit": limit})
