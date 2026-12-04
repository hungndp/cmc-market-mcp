"""MCP stdio server exposing CoinMarketCap market data as tools.

Implements the Model Context Protocol over newline-delimited JSON-RPC 2.0
on stdin/stdout — the transport every MCP host (Claude Desktop, Cursor,
custom agents) speaks.  Implemented directly on the standard library so
the server starts with **zero installation steps**:

    python3 -m cmc_market_mcp            # live mode (needs CMC_API_KEY)
    python3 -m cmc_market_mcp --fixtures # offline sample-data mode

All diagnostics go to stderr; stdout carries protocol messages only.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any, TextIO

from . import __version__
from .client import CMCClient, UrllibTransport
from .errors import CMCError
from .fixtures import FixtureTransport
from .tools import HANDLERS, tool_schemas

SERVER_NAME = "cmc-market-mcp"
DEFAULT_PROTOCOL_VERSION = "2024-11-05"


def load_dotenv(path: Path | None = None) -> None:
    """Minimal .env loader: KEY=VALUE lines, never overriding real env."""
    candidates = [path] if path else [Path.cwd() / ".env", Path(__file__).resolve().parents[2] / ".env"]
    for candidate in candidates:
        if candidate and candidate.exists():
            for line in candidate.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, _, value = line.partition("=")
                os.environ.setdefault(key.strip(), value.strip().strip("'\""))
            return


def build_client(fixtures: bool) -> CMCClient:
    """Construct the API client for live or fixture mode."""
    if fixtures:
        return CMCClient(api_key=None, transport=FixtureTransport())
    load_dotenv()
    return CMCClient(api_key=os.environ.get("CMC_API_KEY"), transport=UrllibTransport())


class MCPServer:
    """A minimal, correct MCP server over stdio."""

    def __init__(self, client: CMCClient) -> None:
        self.client = client

    # -- JSON-RPC plumbing ---------------------------------------------------

    def handle(self, message: dict[str, Any]) -> dict[str, Any] | None:
        """Handle one JSON-RPC message; ``None`` means notification."""
        method = message.get("method", "")
        msg_id = message.get("id")
        params = message.get("params") or {}

        if method == "initialize":
            protocol = params.get("protocolVersion") or DEFAULT_PROTOCOL_VERSION
            return self._result(
                msg_id,
                {
                    "protocolVersion": protocol,
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": SERVER_NAME, "version": __version__},
                },
            )
        if method in ("notifications/initialized", "notifications/cancelled"):
            return None
        if method == "ping":
            return self._result(msg_id, {})
        if method == "tools/list":
            return self._result(msg_id, {"tools": tool_schemas()})
        if method == "tools/call":
            return self._call_tool(msg_id, params)
        if msg_id is None:
            return None
        return self._error(msg_id, -32601, f"method not found: {method}")

    def _call_tool(self, msg_id: Any, params: dict[str, Any]) -> dict[str, Any]:
        name = params.get("name", "")
        arguments = params.get("arguments") or {}
        handler = HANDLERS.get(name)
        if handler is None:
            return self._error(msg_id, -32602, f"unknown tool: {name}")
        try:
            result = handler(self.client, arguments)
        except ValueError as exc:  # bad arguments -> tool-level error
            return self._tool_error(msg_id, f"invalid arguments: {exc}")
        except CMCError as exc:  # API failure -> tool-level error
            return self._tool_error(msg_id, f"CoinMarketCap API error: {exc}")
        except Exception as exc:  # pragma: no cover - defensive
            return self._tool_error(msg_id, f"unexpected error: {exc!r}")
        text = result["summary"] + "\n\n" + json.dumps(result["data"], indent=2)
        return self._result(
            msg_id,
            {
                "content": [{"type": "text", "text": text}],
                "structuredContent": result,
                "isError": False,
            },
        )

    @staticmethod
    def _tool_error(msg_id: Any, message: str) -> dict[str, Any]:
        return MCPServer._result(
            msg_id,
            {
                "content": [{"type": "text", "text": message}],
                "isError": True,
            },
        )

    @staticmethod
    def _result(msg_id: Any, result: dict[str, Any]) -> dict[str, Any]:
        return {"jsonrpc": "2.0", "id": msg_id, "result": result}

    @staticmethod
    def _error(msg_id: Any, code: int, message: str) -> dict[str, Any]:
        return {
            "jsonrpc": "2.0",
            "id": msg_id,
            "error": {"code": code, "message": message},
        }

    # -- stdio loop ------------------------------------------------------------

    def serve(self, stdin: TextIO, stdout: TextIO) -> None:
        for line in stdin:
            line = line.strip()
            if not line:
                continue
            try:
                message = json.loads(line)
            except ValueError:
                print("cmc-market-mcp: ignoring non-JSON input line", file=sys.stderr)
                continue
            response = self.handle(message)
            if response is not None:
                stdout.write(json.dumps(response) + "\n")
                stdout.flush()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="cmc-market-mcp",
        description="MCP server giving LLMs live CoinMarketCap market data.",
    )
    parser.add_argument(
        "--fixtures",
        action="store_true",
        help="serve recorded sample data instead of the live API (no key needed)",
    )
    args = parser.parse_args(argv)

    client = build_client(args.fixtures)
    if not args.fixtures and not os.environ.get("CMC_API_KEY"):
        print(
            "cmc-market-mcp: CMC_API_KEY is not set — live calls will fail. "
            "Export it, add it to a .env file, or run with --fixtures.",
            file=sys.stderr,
        )
    mode = "fixtures" if args.fixtures else "live"
    print(f"cmc-market-mcp {__version__} serving on stdio (mode={mode})", file=sys.stderr)
    MCPServer(client).serve(sys.stdin, sys.stdout)
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
