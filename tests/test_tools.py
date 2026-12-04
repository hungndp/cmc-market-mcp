"""Tests for the MCP tool handlers, run entirely on fixture data."""

from __future__ import annotations

import unittest

from cmc_market_mcp.client import CMCClient
from cmc_market_mcp.fixtures import FixtureTransport
from cmc_market_mcp.tools import HANDLERS, tool_schemas


def fixture_client() -> CMCClient:
    return CMCClient(api_key=None, transport=FixtureTransport())


class SchemaTests(unittest.TestCase):
    def test_six_tools_registered(self):
        names = [t["name"] for t in tool_schemas()]
        self.assertEqual(
            names,
            [
                "get_latest_quotes",
                "get_new_listings",
                "get_trending",
                "get_top_movers",
                "get_global_metrics",
                "get_fear_and_greed",
            ],
        )
        for schema in tool_schemas():
            self.assertNotIn("handler", schema)
            self.assertEqual(schema["inputSchema"]["type"], "object")


class QuoteToolTests(unittest.TestCase):
    def setUp(self):
        self.client = fixture_client()

    def test_quotes_for_two_symbols(self):
        result = HANDLERS["get_latest_quotes"](
            self.client, {"symbols": "BTC,ETH"}
        )
        rows = result["data"]
        self.assertEqual([r["symbol"] for r in rows], ["BTC", "ETH"])
        self.assertAlmostEqual(rows[0]["price"], 97412.55)
        self.assertIn("BTC is trading at", result["summary"])
        self.assertEqual(result["meta"]["source"], "fixture sample data")

    def test_symbols_accept_list_and_lowercase(self):
        result = HANDLERS["get_latest_quotes"](
            self.client, {"symbols": ["btc", "sol"]}
        )
        self.assertEqual([r["symbol"] for r in result["data"]], ["BTC", "SOL"])

    def test_unknown_symbol_reports_error_row(self):
        result = HANDLERS["get_latest_quotes"](self.client, {"symbols": "ZZZZ"})
        self.assertEqual(result["data"][0]["symbol"], "ZZZZ")
        self.assertIn("error", result["data"][0])

    def test_missing_symbols_is_a_value_error(self):
        with self.assertRaises(ValueError):
            HANDLERS["get_latest_quotes"](self.client, {})


class MarketToolTests(unittest.TestCase):
    def setUp(self):
        self.client = fixture_client()

    def test_new_listings_trimmed_to_limit(self):
        result = HANDLERS["get_new_listings"](self.client, {"limit": 3})
        self.assertEqual(len(result["data"]), 3)
        self.assertEqual(result["data"][0]["symbol"], "NEBC")
        self.assertEqual(result["data"][0]["platform"], "Ethereum")

    def test_trending(self):
        result = HANDLERS["get_trending"](self.client, {"limit": 2})
        self.assertEqual([r["symbol"] for r in result["data"]], ["BTC", "DOGE"])

    def test_top_movers_both_directions(self):
        result = HANDLERS["get_top_movers"](self.client, {"limit": 2})
        self.assertEqual(len(result["data"]["gainers"]), 2)
        self.assertEqual(len(result["data"]["losers"]), 2)
        self.assertEqual(result["data"]["gainers"][0]["symbol"], "NEBC")

    def test_top_movers_gainers_only(self):
        result = HANDLERS["get_top_movers"](
            self.client, {"direction": "gainers"}
        )
        self.assertIn("gainers", result["data"])
        self.assertNotIn("losers", result["data"])

    def test_top_movers_rejects_bad_period(self):
        with self.assertRaises(ValueError):
            HANDLERS["get_top_movers"](self.client, {"time_period": "3d"})

    def test_global_metrics_dominance_rising(self):
        result = HANDLERS["get_global_metrics"](self.client, {})
        data = result["data"]
        self.assertEqual(data["btc_dominance_direction"], "rising")
        self.assertAlmostEqual(data["btc_dominance_percent"], 57.4)
        self.assertIn("rising", result["summary"])

    def test_fear_and_greed_latest_only(self):
        result = HANDLERS["get_fear_and_greed"](self.client, {})
        self.assertEqual(result["data"]["value"], 34)
        self.assertEqual(result["data"]["value_classification"], "Fear")
        self.assertNotIn("history", result["data"])

    def test_fear_and_greed_week_trend(self):
        result = HANDLERS["get_fear_and_greed"](self.client, {"days": 7})
        data = result["data"]
        self.assertEqual(len(data["history"]), 7)
        self.assertEqual(data["change_over_period"], -7)
        self.assertEqual(data["trend"], "more fearful")

    def test_limit_validation(self):
        with self.assertRaises(ValueError):
            HANDLERS["get_trending"](self.client, {"limit": 0})


if __name__ == "__main__":
    unittest.main()
