"""Tests for the CoinMarketCap client: parsing, errors, retries, caching."""

from __future__ import annotations

import json
import unittest

from cmc_market_mcp.client import CMCClient, TransportResponse
from cmc_market_mcp.errors import (
    AuthenticationError,
    MissingApiKeyError,
    RateLimitError,
    ServerError,
)
from cmc_market_mcp.fixtures import FixtureTransport


def _envelope(data, credit_count=1, error_code=0, error_message=None):
    return json.dumps(
        {
            "status": {
                "timestamp": "2026-12-04T05:12:31.000Z",
                "error_code": error_code,
                "error_message": error_message,
                "credit_count": credit_count,
            },
            "data": data,
        }
    ).encode()


class StubTransport:
    """Returns queued responses and counts invocations."""

    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = 0

    def __call__(self, method, url, params, headers):
        self.calls += 1
        return self.responses.pop(0)


class FixtureClientTests(unittest.TestCase):
    def setUp(self):
        self.transport_calls = 0
        fixture = FixtureTransport()

        def counting(method, url, params, headers):
            self.transport_calls += 1
            return fixture(method, url, params, headers)

        self.client = CMCClient(api_key=None, transport=counting)

    def test_quotes_come_back_with_data(self):
        data = self.client.quotes_latest(["BTC"])
        self.assertIn("BTC", data)
        self.assertAlmostEqual(data["BTC"][0]["quote"]["USD"]["price"], 97412.55)

    def test_credits_are_tracked(self):
        self.client.quotes_latest(["BTC"])
        self.assertEqual(self.client.credits_used, 1)

    def test_cache_prevents_duplicate_calls(self):
        self.client.quotes_latest(["BTC"])
        self.client.quotes_latest(["BTC"])
        self.assertEqual(self.transport_calls, 1)
        self.assertEqual(self.client.credits_used, 1)

    def test_different_params_miss_cache(self):
        self.client.quotes_latest(["BTC"])
        self.client.quotes_latest(["ETH"])
        self.assertEqual(self.transport_calls, 2)


class ErrorMappingTests(unittest.TestCase):
    def test_401_maps_to_authentication_error(self):
        transport = StubTransport(
            [TransportResponse(401, {}, _envelope(None, 0, 1002, "API key missing"))]
        )
        client = CMCClient(api_key="bad", transport=transport)
        with self.assertRaises(AuthenticationError):
            client.global_metrics()

    def test_400_maps_to_bad_request_without_retry(self):
        transport = StubTransport(
            [TransportResponse(400, {}, _envelope(None, 0, 400, "invalid symbol"))]
        )
        client = CMCClient(api_key="k", transport=transport, sleeper=lambda s: None)
        from cmc_market_mcp.errors import BadRequestError

        with self.assertRaises(BadRequestError):
            client.quotes_latest(["NOPE"])
        self.assertEqual(transport.calls, 1)  # no retries on 4xx

    def test_missing_key_blocks_live_client(self):
        # Default transport is the live urllib one; with no key the client
        # must refuse before any network call happens.
        client = CMCClient(api_key=None)
        self.assertTrue(client.live)
        with self.assertRaises(MissingApiKeyError):
            client.global_metrics()


class RetryTests(unittest.TestCase):
    def _client(self, transport, **kwargs):
        kwargs.setdefault("sleeper", lambda s: None)
        kwargs.setdefault("jitter", lambda a, b: 0.0)
        kwargs.setdefault("backoff_base", 0.0)
        return CMCClient(api_key="k", transport=transport, **kwargs)

    def test_429_then_success_retries(self):
        transport = StubTransport(
            [
                TransportResponse(429, {}, _envelope(None, 0, 1008, "rate limited")),
                TransportResponse(429, {}, _envelope(None, 0, 1008, "rate limited")),
                TransportResponse(200, {}, _envelope({"ok": True})),
            ]
        )
        client = self._client(transport)
        self.assertEqual(client.global_metrics(), {"ok": True})
        self.assertEqual(transport.calls, 3)

    def test_persistent_500_raises_server_error(self):
        transport = StubTransport(
            [TransportResponse(500, {}, _envelope(None, 0, 500, "boom"))] * 3
        )
        client = self._client(transport)
        with self.assertRaises(ServerError):
            client.global_metrics()
        self.assertEqual(transport.calls, 3)

    def test_persistent_429_raises_rate_limit(self):
        transport = StubTransport(
            [TransportResponse(429, {"Retry-After": "2"}, _envelope(None, 0, 1008, "rl"))] * 2
        )
        client = self._client(transport, max_retries=2)
        with self.assertRaises(RateLimitError) as ctx:
            client.global_metrics()
        self.assertEqual(ctx.exception.retry_after, 2.0)


if __name__ == "__main__":
    unittest.main()
