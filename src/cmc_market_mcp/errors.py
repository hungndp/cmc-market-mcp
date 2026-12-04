"""Error types raised by the CoinMarketCap client.

Every error carries the HTTP status (when there is one) and the CMC
``error_code`` from the response envelope so callers — and the MCP layer —
can turn failures into clean, actionable messages instead of tracebacks.
"""

from __future__ import annotations


class CMCError(Exception):
    """Base class for all errors raised by this package."""

    def __init__(
        self,
        message: str,
        *,
        http_status: int | None = None,
        error_code: int | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.http_status = http_status
        self.error_code = error_code

    def __str__(self) -> str:  # pragma: no cover - trivial
        parts = [self.message]
        if self.error_code is not None:
            parts.append(f"cmc_error_code={self.error_code}")
        if self.http_status is not None:
            parts.append(f"http_status={self.http_status}")
        return " | ".join(parts)


class MissingApiKeyError(CMCError):
    """Raised when a live call is attempted without CMC_API_KEY set."""


class AuthenticationError(CMCError):
    """HTTP 401/403 — the API key is missing, invalid, or lacks the plan."""


class BadRequestError(CMCError):
    """HTTP 400 — the request parameters were rejected by the API."""


class RateLimitError(CMCError):
    """HTTP 429 — rate limit hit; ``retry_after`` is in seconds when known."""

    def __init__(
        self,
        message: str,
        *,
        http_status: int | None = 429,
        error_code: int | None = None,
        retry_after: float | None = None,
    ) -> None:
        super().__init__(message, http_status=http_status, error_code=error_code)
        self.retry_after = retry_after


class ServerError(CMCError):
    """HTTP 5xx — the API itself failed; safe to retry with backoff."""


class NetworkError(CMCError):
    """The request never produced an HTTP response (DNS, timeout, reset)."""


class FixtureNotFoundError(CMCError):
    """A fixture-mode request hit an endpoint with no recorded fixture."""
