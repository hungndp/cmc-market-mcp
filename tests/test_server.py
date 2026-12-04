"""Tests for the MCP protocol layer, in-process and over real stdio."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

from cmc_market_mcp.client import CMCClient
from cmc_market_mcp.fixtures import FixtureTransport
from cmc_market_mcp.server import MCPServer

REPO_ROOT = Path(__file__).resolve().parents[1]


def fixture_server() -> MCPServer:
    return MCPServer(CMCClient(api_key=None, transport=FixtureTransport()))


class InProcessProtocolTests(unittest.TestCase):
    def setUp(self):
        self.server = fixture_server()

    def test_initialize_negotiates_version(self):
        response = self.server.handle(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {"protocolVersion": "2024-11-05"},
            }
        )
        self.assertEqual(response["result"]["protocolVersion"], "2024-11-05")
        self.assertEqual(response["result"]["serverInfo"]["name"], "cmc-market-mcp")

    def test_notification_gets_no_response(self):
        self.assertIsNone(
            self.server.handle({"jsonrpc": "2.0", "method": "notifications/initialized"})
        )

    def test_tools_list(self):
        response = self.server.handle(
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}
        )
        self.assertEqual(len(response["result"]["tools"]), 6)

    def test_tools_call_returns_content_and_structure(self):
        response = self.server.handle(
            {
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {"name": "get_fear_and_greed", "arguments": {"days": 1}},
            }
        )
        result = response["result"]
        self.assertFalse(result["isError"])
        self.assertIn("Fear", result["content"][0]["text"])
        self.assertEqual(result["structuredContent"]["data"]["value"], 34)

    def test_unknown_tool_is_a_jsonrpc_error(self):
        response = self.server.handle(
            {
                "jsonrpc": "2.0",
                "id": 4,
                "method": "tools/call",
                "params": {"name": "nope", "arguments": {}},
            }
        )
        self.assertIn("error", response)

    def test_bad_arguments_become_tool_errors_not_crashes(self):
        response = self.server.handle(
            {
                "jsonrpc": "2.0",
                "id": 5,
                "method": "tools/call",
                "params": {"name": "get_top_movers", "arguments": {"time_period": "3d"}},
            }
        )
        self.assertTrue(response["result"]["isError"])
        self.assertIn("time_period", response["result"]["content"][0]["text"])

    def test_unknown_method_is_an_error(self):
        response = self.server.handle(
            {"jsonrpc": "2.0", "id": 6, "method": "resources/list", "params": {}}
        )
        self.assertEqual(response["error"]["code"], -32601)


class StdioEndToEndTests(unittest.TestCase):
    """Spawn the real server and speak MCP to it over pipes."""

    def test_stdio_round_trip(self):
        env = dict(os.environ)
        env["PYTHONPATH"] = str(REPO_ROOT / "src")
        proc = subprocess.Popen(
            [sys.executable, "-m", "cmc_market_mcp", "--fixtures"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            env=env,
            cwd=str(REPO_ROOT),
        )
        try:
            def rpc(msg_id, method, params=None):
                proc.stdin.write(
                    json.dumps(
                        {
                            "jsonrpc": "2.0",
                            "id": msg_id,
                            "method": method,
                            "params": params or {},
                        }
                    )
                    + "\n"
                )
                proc.stdin.flush()
                return json.loads(proc.stdout.readline())

            hello = rpc(1, "initialize", {"protocolVersion": "2024-11-05"})
            self.assertEqual(hello["result"]["serverInfo"]["name"], "cmc-market-mcp")
            call = rpc(
                2,
                "tools/call",
                {"name": "get_global_metrics", "arguments": {}},
            )
            self.assertFalse(call["result"]["isError"])
            self.assertEqual(
                call["result"]["structuredContent"]["data"]["btc_dominance_direction"],
                "rising",
            )
        finally:
            proc.terminate()
            proc.wait(timeout=5)
            proc.stdin.close()
            proc.stdout.close()


if __name__ == "__main__":
    unittest.main()
