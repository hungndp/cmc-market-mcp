#!/usr/bin/env python3
"""Demo agent for cmc-market-mcp.

Spawns the MCP server as a subprocess and talks to it over real MCP
(JSON-RPC on stdio) — no shortcuts, the exact path any MCP host would use.
For each scripted market question the agent:

1. plans which tools answer it (small deterministic planner),
2. calls the tools through the protocol,
3. prints the full question -> tool-calls -> answer trace,
4. composes a grounded answer from the tool results only.

Usage:
    python3 demo/demo_agent.py --fixtures   # offline sample data, no key
    python3 demo/demo_agent.py --live       # real API (needs CMC_API_KEY)

In a production agent the planner/composer would be an LLM; here they are
deterministic so the demo is reproducible and runs in seconds.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]

QUESTIONS = [
    "What's new and moving in crypto today?",
    "Is BTC dominance rising, and how big is the whole market?",
    "How fearful or greedy is the market right now, and what are BTC and ETH doing?",
]


# -- tiny MCP client ---------------------------------------------------------


class MCPClient:
    """Speaks newline-delimited JSON-RPC to a spawned MCP server."""

    def __init__(self, proc: subprocess.Popen) -> None:
        self.proc = proc
        self._next_id = 1

    def _send(self, payload: dict[str, Any]) -> None:
        assert self.proc.stdin is not None
        self.proc.stdin.write(json.dumps(payload) + "\n")
        self.proc.stdin.flush()

    def request(self, method: str, params: dict[str, Any] | None = None) -> Any:
        msg_id = self._next_id
        self._next_id += 1
        self._send(
            {"jsonrpc": "2.0", "id": msg_id, "method": method, "params": params or {}}
        )
        assert self.proc.stdout is not None
        while True:
            line = self.proc.stdout.readline()
            if not line:
                raise RuntimeError("MCP server closed the connection")
            message = json.loads(line)
            if message.get("id") != msg_id:
                continue
            if "error" in message:
                raise RuntimeError(f"JSON-RPC error: {message['error']}")
            return message["result"]

    def notify(self, method: str) -> None:
        self._send({"jsonrpc": "2.0", "method": method})

    def call_tool(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        result = self.request("tools/call", {"name": name, "arguments": arguments})
        if result.get("isError"):
            text = result["content"][0]["text"] if result.get("content") else "error"
            raise RuntimeError(f"tool {name} failed: {text}")
        return result["structuredContent"]


def spawn_server(fixtures: bool) -> subprocess.Popen:
    env = dict(os.environ)
    env["PYTHONPATH"] = str(REPO_ROOT / "src")
    command = [sys.executable, "-m", "cmc_market_mcp"]
    if fixtures:
        command.append("--fixtures")
    return subprocess.Popen(
        command,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
        env=env,
        cwd=str(REPO_ROOT),
    )


# -- planner + answer composers -----------------------------------------------


def plan(question: str) -> list[tuple[str, dict[str, Any]]]:
    """Map a question to the tool calls that answer it."""
    q = question.lower()
    if "new" in q and "moving" in q:
        return [
            ("get_new_listings", {"limit": 5}),
            ("get_trending", {"limit": 5}),
            ("get_top_movers", {"limit": 5, "time_period": "24h"}),
        ]
    if "dominance" in q:
        return [
            ("get_global_metrics", {}),
            ("get_latest_quotes", {"symbols": "BTC"}),
        ]
    if "fear" in q or "greedy" in q or "sentiment" in q:
        return [
            ("get_fear_and_greed", {"days": 7}),
            ("get_latest_quotes", {"symbols": "BTC,ETH"}),
        ]
    return [("get_latest_quotes", {"symbols": "BTC,ETH"})]


def _fmt_usd(value: float | None) -> str:
    if value is None:
        return "n/a"
    if abs(value) >= 1e12:
        return f"${value / 1e12:,.2f}T"
    if abs(value) >= 1e9:
        return f"${value / 1e9:,.2f}B"
    if abs(value) >= 1:
        return f"${value:,.2f}"
    return f"${value:,.4f}"


def _fmt_pct(value: float | None) -> str:
    return "n/a" if value is None else f"{value:+.2f}%"


def compose(question: str, results: list[tuple[str, dict[str, Any]]]) -> str:
    """Compose the final answer strictly from tool results."""
    by_tool = {name: res["data"] for name, res in results}
    q = question.lower()

    if any(t in by_tool for t in ("get_new_listings", "get_trending", "get_top_movers")):
        parts: list[str] = []
        if "get_new_listings" in by_tool:
            new = by_tool["get_new_listings"]
            newest = ", ".join(
                f"{c['name']} ({c['symbol']}, added {str(c.get('date_added'))[:10]})"
                for c in new[:3]
            )
            parts.append(f"Newest listings: {newest}.")
        if "get_trending" in by_tool:
            trending = by_tool["get_trending"]
            trend_names = ", ".join(c["symbol"] for c in trending[:3])
            parts.append(f"Trending now: {trend_names}.")
        if "get_top_movers" in by_tool:
            movers = by_tool["get_top_movers"]
            if movers.get("gainers") and movers.get("losers"):
                gainer = movers["gainers"][0]
                loser = movers["losers"][0]
                parts.append(
                    f"Biggest 24h mover up is {gainer['name']} ({gainer['symbol']}) "
                    f"{_fmt_pct(gainer['percent_change_24h'])} at {_fmt_usd(gainer['price'])}; "
                    f"biggest loser is {loser['name']} ({loser['symbol']}) "
                    f"{_fmt_pct(loser['percent_change_24h'])}."
                )
        if parts:
            return " ".join(parts)

    if "get_global_metrics" in by_tool:
        m = by_tool["get_global_metrics"]
        btc = by_tool["get_latest_quotes"][0]
        return (
            f"Yes — BTC dominance is {m['btc_dominance_direction']}: it is "
            f"{m['btc_dominance_percent']:.2f}% of the market now versus "
            f"{m['btc_dominance_yesterday_percent']:.2f}% yesterday "
            f"({_fmt_pct(m['btc_dominance_24h_change_percent'])}). The total "
            f"crypto market cap is {_fmt_usd(m['total_market_cap'])} with "
            f"{_fmt_usd(m['total_volume_24h'])} traded in 24h, and BTC itself "
            f"is at {_fmt_usd(btc['price'])} ({_fmt_pct(btc['percent_change_24h'])} in 24h)."
        )

    if "get_fear_and_greed" in by_tool:
        fg = by_tool["get_fear_and_greed"]
        quotes = by_tool["get_latest_quotes"]
        quote_bits = "; ".join(
            f"{c['symbol']} {_fmt_usd(c['price'])} ({_fmt_pct(c['percent_change_24h'])} 24h)"
            for c in quotes
        )
        trend = ""
        if "change_over_period" in fg:
            trend = (
                f" Over the last 7 days the index moved {fg['change_over_period']:+d} "
                f"points — sentiment is getting {fg['trend']}."
            )
        return (
            f"The Fear & Greed index reads {fg['value']} — "
            f"{fg['value_classification']}.{trend} Meanwhile: {quote_bits}."
        )

    return "No answer could be composed from the tool results."


# -- main -----------------------------------------------------------------------


def run(fixtures: bool) -> int:
    mode = "FIXTURES (sample data)" if fixtures else "LIVE CoinMarketCap API"
    print("=" * 72)
    print(f"cmc-market-mcp demo agent — mode: {mode}")
    print("=" * 72)

    proc = spawn_server(fixtures)
    client = MCPClient(proc)
    try:
        hello = client.request(
            "initialize",
            {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "demo-agent", "version": "1.0.0"},
            },
        )
        client.notify("notifications/initialized")
        server = hello["serverInfo"]
        print(f"\n[handshake] connected to {server['name']} v{server['version']} "
              f"(protocol {hello['protocolVersion']})")

        tools = client.request("tools/list")["tools"]
        print(f"[tools/list] {len(tools)} tools available: "
              + ", ".join(t["name"] for t in tools))

        total_failures = 0
        for index, question in enumerate(QUESTIONS, start=1):
            print("\n" + "-" * 72)
            print(f"Q{index}: {question}")
            steps = plan(question)
            print(f"[plan] {len(steps)} tool call(s): "
                  + ", ".join(name for name, _ in steps))
            results: list[tuple[str, dict[str, Any]]] = []
            failures = 0
            for name, arguments in steps:
                print(f"  -> tools/call {name}({json.dumps(arguments)})")
                try:
                    result = client.call_tool(name, arguments)
                except RuntimeError as exc:
                    failures += 1
                    total_failures += 1
                    print(f"     error: {exc}")
                    continue
                results.append((name, result))
                print(f"     summary: {result['summary']}")
                print(f"     meta: endpoint={result['meta']['endpoint']} "
                      f"credits_used_total={result['meta']['credits_used_total']} "
                      f"source={result['meta']['source']}")
            answer = compose(question, results)
            print(f"\nANSWER: {answer}")
        if total_failures:
            print(f"\n[note] {total_failures} tool call(s) above were refused by the "
                  "current API plan (free Basic). Those endpoints unlock on the "
                  "Startup tier CoinMarketCap grants to hackathon entrants; the "
                  "agent answers from whichever tools the plan allows.")
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()

    print("\n" + "=" * 72)
    print("Demo complete.")
    return 0


def _load_dotenv() -> None:
    """Minimal .env loader (same rules as the server): KEY=VALUE lines from
    ./.env or the repo-root .env, never overriding the real environment."""
    for candidate in (Path.cwd() / ".env", REPO_ROOT / ".env"):
        try:
            lines = candidate.read_text(encoding="utf-8").splitlines()
        except OSError:
            continue
        for line in lines:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip().strip("'\""))
        break


def main() -> int:
    parser = argparse.ArgumentParser(description="Demo agent for cmc-market-mcp.")
    group = parser.add_mutually_exclusive_group()
    group.add_argument(
        "--fixtures",
        action="store_true",
        help="run against recorded sample data (default when no key is set)",
    )
    group.add_argument(
        "--live",
        action="store_true",
        help="run against the live CoinMarketCap API (requires CMC_API_KEY)",
    )
    args = parser.parse_args()

    if args.live:
        _load_dotenv()
        if not os.environ.get("CMC_API_KEY"):
            print(
                "error: --live needs CMC_API_KEY in the environment or a .env file.",
                file=sys.stderr,
            )
            return 2
        return run(fixtures=False)
    return run(fixtures=True)


if __name__ == "__main__":
    raise SystemExit(main())
