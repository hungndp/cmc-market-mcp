"""MCP tool definitions and handlers.

Each handler takes a :class:`~cmc_market_mcp.client.CMCClient` plus the
tool arguments and returns a plain ``dict`` with:

* ``summary`` — one or two human/LLM-readable sentences;
* ``data`` — the trimmed, structured payload (raw CMC responses are huge;
  handlers project them down to the fields an agent actually reasons over);
* ``meta`` — provenance: which endpoint served the answer, how many API
  credits the client has spent so far, and whether the data is live or
  fixture sample data.

Argument validation lives here too, so bad input becomes a clean
``ValueError`` that the server layer turns into an MCP tool error.
"""

from __future__ import annotations

from typing import Any, Callable

from .client import CMCClient

Handler = Callable[[CMCClient, dict[str, Any]], dict[str, Any]]

TIME_PERIODS = ("1h", "24h", "7d", "30d")


# -- formatting helpers -----------------------------------------------------


def _usd(value: float | None) -> str:
    if value is None:
        return "n/a"
    if abs(value) >= 1:
        return f"${value:,.2f}"
    return f"${value:,.6f}"


def _pct(value: float | None) -> str:
    if value is None:
        return "n/a"
    return f"{value:+.2f}%"


def _big_usd(value: float | None) -> str:
    if value is None:
        return "n/a"
    for suffix, scale in (("T", 1e12), ("B", 1e9), ("M", 1e6)):
        if abs(value) >= scale:
            return f"${value / scale:,.2f}{suffix}"
    return _usd(value)


def _quote_block(coin: dict[str, Any], convert: str) -> dict[str, Any]:
    quote = (coin.get("quote") or {}).get(convert) or {}
    return {
        "name": coin.get("name"),
        "symbol": coin.get("symbol"),
        "price": quote.get("price"),
        "percent_change_1h": quote.get("percent_change_1h"),
        "percent_change_24h": quote.get("percent_change_24h"),
        "percent_change_7d": quote.get("percent_change_7d"),
        "market_cap": quote.get("market_cap"),
        "volume_24h": quote.get("volume_24h"),
        "last_updated": quote.get("last_updated"),
    }


def _result(
    client: CMCClient, endpoint: str, summary: str, data: Any
) -> dict[str, Any]:
    return {
        "summary": summary,
        "data": data,
        "meta": {
            "endpoint": endpoint,
            "credits_used_total": client.credits_used,
            "source": "live CoinMarketCap API" if client.live else "fixture sample data",
        },
    }


# -- handlers -----------------------------------------------------------------


def get_latest_quotes(client: CMCClient, args: dict[str, Any]) -> dict[str, Any]:
    raw_symbols = args.get("symbols")
    if isinstance(raw_symbols, str):
        symbols = [s.strip().upper() for s in raw_symbols.split(",") if s.strip()]
    elif isinstance(raw_symbols, list):
        symbols = [str(s).strip().upper() for s in raw_symbols if str(s).strip()]
    else:
        raise ValueError("argument 'symbols' must be a comma-separated string or a list")
    if not symbols:
        raise ValueError("argument 'symbols' must name at least one symbol, e.g. 'BTC'")
    convert = str(args.get("currency", "USD")).upper()

    payload = client.quotes_latest(symbols, convert)
    rows: list[dict[str, Any]] = []
    if isinstance(payload, dict):
        for symbol in symbols:
            entry = payload.get(symbol)
            if entry is None:  # CMC is case-sensitive on keys; try any case
                entry = next(
                    (v for k, v in payload.items() if k.upper() == symbol), None
                )
            if entry is None:
                rows.append({"symbol": symbol, "error": "not returned by the API"})
                continue
            coin = entry[0] if isinstance(entry, list) else entry
            rows.append(_quote_block(coin, convert))
    found = [r for r in rows if "error" not in r]
    if found:
        lead = found[0]
        summary = (
            f"{lead['symbol']} is trading at {_usd(lead['price'])} "
            f"({_pct(lead['percent_change_24h'])} in 24h)"
            + (f"; {len(found)} quotes returned." if len(found) > 1 else ".")
        )
    else:
        summary = "No quotes were returned for the requested symbols."
    return _result(client, "/v1/cryptocurrency/quotes/latest", summary, rows)


def get_new_listings(client: CMCClient, args: dict[str, Any]) -> dict[str, Any]:
    limit = _limit(args)
    convert = str(args.get("currency", "USD")).upper()
    payload = client.listings_new(limit, convert)
    rows = []
    for coin in payload or []:
        block = _quote_block(coin, convert)
        block["date_added"] = coin.get("date_added")
        block["platform"] = (coin.get("platform") or {}).get("name")
        rows.append(block)
    names = ", ".join(f"{r['symbol']}" for r in rows[:3])
    summary = (
        f"{len(rows)} newest listings on CoinMarketCap"
        + (f"; most recent include {names}." if names else ".")
    )
    return _result(client, "/v1/cryptocurrency/listings/new", summary, rows)


def get_trending(client: CMCClient, args: dict[str, Any]) -> dict[str, Any]:
    limit = _limit(args)
    convert = str(args.get("currency", "USD")).upper()
    payload = client.trending_latest(limit, convert)
    rows = [_quote_block(coin, convert) for coin in payload or []]
    names = ", ".join(f"{r['symbol']}" for r in rows[:3])
    summary = (
        f"Top {len(rows)} trending coins right now"
        + (f"; leading the list: {names}." if names else ".")
    )
    return _result(client, "/v1/cryptocurrency/trending/latest", summary, rows)


def get_top_movers(client: CMCClient, args: dict[str, Any]) -> dict[str, Any]:
    limit = _limit(args)
    time_period = str(args.get("time_period", "24h"))
    if time_period not in TIME_PERIODS:
        raise ValueError(
            f"argument 'time_period' must be one of {', '.join(TIME_PERIODS)}"
        )
    direction = str(args.get("direction", "both"))
    if direction not in ("both", "gainers", "losers"):
        raise ValueError("argument 'direction' must be 'both', 'gainers' or 'losers'")
    convert = str(args.get("currency", "USD")).upper()

    payload = client.gainers_losers(limit, time_period, convert) or {}
    gainers = [_quote_block(c, convert) for c in payload.get("gainers") or []]
    losers = [_quote_block(c, convert) for c in payload.get("losers") or []]
    data: dict[str, Any] = {"time_period": time_period}
    if direction in ("both", "gainers"):
        data["gainers"] = gainers
    if direction in ("both", "losers"):
        data["losers"] = losers
    bits = []
    if gainers and direction != "losers":
        bits.append(
            f"top gainer {gainers[0]['symbol']} {_pct(gainers[0]['percent_change_24h'])}"
        )
    if losers and direction != "gainers":
        bits.append(
            f"top loser {losers[0]['symbol']} {_pct(losers[0]['percent_change_24h'])}"
        )
    summary = f"Biggest movers over {time_period}: " + (
        "; ".join(bits) if bits else "no movers returned."
    )
    return _result(
        client, "/v1/cryptocurrency/trending/gainers-losers", summary, data
    )


def get_global_metrics(client: CMCClient, args: dict[str, Any]) -> dict[str, Any]:
    convert = str(args.get("currency", "USD")).upper()
    payload = client.global_metrics(convert) or {}
    quote = (payload.get("quote") or {}).get(convert) or {}
    dominance_now = payload.get("btc_dominance")
    dominance_yday = payload.get("btc_dominance_yesterday")
    dominance_change = payload.get("btc_dominance_24h_percentage_change")
    if dominance_change is None and dominance_now is not None and dominance_yday:
        dominance_change = round(
            (dominance_now - dominance_yday) / dominance_yday * 100, 4
        )
    direction = (
        "rising" if (dominance_change or 0) > 0
        else "falling" if (dominance_change or 0) < 0
        else "flat"
    )
    data = {
        "total_market_cap": quote.get("total_market_cap"),
        "total_volume_24h": quote.get("total_volume_24h"),
        "total_volume_24h_reported": quote.get("total_volume_24h_reported"),
        "btc_dominance_percent": dominance_now,
        "btc_dominance_yesterday_percent": dominance_yday,
        "btc_dominance_24h_change_percent": dominance_change,
        "btc_dominance_direction": direction,
        "eth_dominance_percent": payload.get("eth_dominance"),
        "active_cryptocurrencies": payload.get("active_cryptocurrencies"),
        "active_exchanges": payload.get("active_exchanges"),
        "last_updated": payload.get("last_updated"),
    }
    summary = (
        f"Total crypto market cap is {_big_usd(data['total_market_cap'])}; "
        f"BTC dominance is {dominance_now:.2f}% and {direction} "
        f"({_pct(dominance_change)} vs yesterday)."
        if dominance_now is not None
        else "Global metrics returned without a BTC dominance figure."
    )
    return _result(client, "/v1/global-metrics/quotes/latest", summary, data)


def get_fear_and_greed(client: CMCClient, args: dict[str, Any]) -> dict[str, Any]:
    days = args.get("days", 1)
    try:
        days = int(days)
    except (TypeError, ValueError):
        raise ValueError("argument 'days' must be an integer between 1 and 30")
    if not 1 <= days <= 30:
        raise ValueError("argument 'days' must be between 1 and 30")

    latest = client.fear_and_greed_latest() or {}
    data: dict[str, Any] = {
        "value": latest.get("value"),
        "value_classification": latest.get("value_classification"),
        "timestamp": latest.get("timestamp"),
    }
    if days > 1:
        history_payload = client.fear_and_greed_history(days)
        if isinstance(history_payload, list):
            rows = history_payload
        elif isinstance(history_payload, dict):
            rows = history_payload.get("data") or []
        else:
            rows = []
        data["history"] = [
            {
                "value": row.get("value"),
                "value_classification": row.get("value_classification"),
                "timestamp": row.get("timestamp"),
            }
            for row in rows
        ]
        if rows:
            oldest = rows[-1].get("value")
            if oldest is not None and latest.get("value") is not None:
                delta = latest["value"] - oldest
                data["change_over_period"] = delta
                data["trend"] = (
                    "greedier" if delta > 0 else "more fearful" if delta < 0 else "unchanged"
                )
    summary = (
        f"Fear & Greed index is {data['value']} ({data['value_classification']})"
        + (
            f"; over the last {days} days it has become {data['trend']} "
            f"({data['change_over_period']:+d} points)."
            if "trend" in data
            else "."
        )
    )
    return _result(client, "/v3/fear-and-greed/latest", summary, data)


def _limit(args: dict[str, Any], default: int = 10) -> int:
    raw = args.get("limit", default)
    try:
        limit = int(raw)
    except (TypeError, ValueError):
        raise ValueError("argument 'limit' must be an integer between 1 and 100")
    if not 1 <= limit <= 100:
        raise ValueError("argument 'limit' must be between 1 and 100")
    return limit


# -- registry -------------------------------------------------------------------

TOOLS: list[dict[str, Any]] = [
    {
        "name": "get_latest_quotes",
        "description": (
            "Get the latest price, 1h/24h/7d percent changes, market cap and "
            "24h volume for one or more cryptocurrencies by symbol "
            "(e.g. BTC, ETH, SOL) from CoinMarketCap."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "symbols": {
                    "type": "string",
                    "description": "Comma-separated symbols, e.g. 'BTC,ETH,SOL'.",
                },
                "currency": {
                    "type": "string",
                    "description": "Quote currency, default 'USD'.",
                    "default": "USD",
                },
            },
            "required": ["symbols"],
        },
        "handler": get_latest_quotes,
    },
    {
        "name": "get_new_listings",
        "description": (
            "List the most recently added cryptocurrencies on CoinMarketCap, "
            "with price, market cap and the platform they were issued on. "
            "Useful for spotting brand-new projects."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "limit": {"type": "integer", "default": 10, "minimum": 1, "maximum": 100},
                "currency": {"type": "string", "default": "USD"},
            },
        },
        "handler": get_new_listings,
    },
    {
        "name": "get_trending",
        "description": (
            "Get the coins trending on CoinMarketCap right now (most searched "
            "and most watched), with live prices and 24h changes."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "limit": {"type": "integer", "default": 10, "minimum": 1, "maximum": 100},
                "currency": {"type": "string", "default": "USD"},
            },
        },
        "handler": get_trending,
    },
    {
        "name": "get_top_movers",
        "description": (
            "Get the top gaining and losing cryptocurrencies over a time "
            "period (1h, 24h, 7d or 30d), ranked by percent change."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "limit": {"type": "integer", "default": 10, "minimum": 1, "maximum": 100},
                "time_period": {
                    "type": "string",
                    "enum": list(TIME_PERIODS),
                    "default": "24h",
                },
                "direction": {
                    "type": "string",
                    "enum": ["both", "gainers", "losers"],
                    "default": "both",
                },
                "currency": {"type": "string", "default": "USD"},
            },
        },
        "handler": get_top_movers,
    },
    {
        "name": "get_global_metrics",
        "description": (
            "Get aggregate crypto market metrics: total market cap, total "
            "24h volume, BTC and ETH dominance — including whether BTC "
            "dominance is rising or falling versus yesterday."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "currency": {"type": "string", "default": "USD"},
            },
        },
        "handler": get_global_metrics,
    },
    {
        "name": "get_fear_and_greed",
        "description": (
            "Get the CoinMarketCap Fear & Greed index (0 = extreme fear, "
            "100 = extreme greed). Pass days > 1 to also get the recent "
            "daily history and the sentiment trend."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "days": {
                    "type": "integer",
                    "default": 1,
                    "minimum": 1,
                    "maximum": 30,
                    "description": "1 for just the latest value; up to 30 for history + trend.",
                },
            },
        },
        "handler": get_fear_and_greed,
    },
]

HANDLERS: dict[str, Handler] = {tool["name"]: tool["handler"] for tool in TOOLS}


def tool_schemas() -> list[dict[str, Any]]:
    """The MCP-facing tool list (handlers stripped)."""
    return [
        {key: tool[key] for key in ("name", "description", "inputSchema")}
        for tool in TOOLS
    ]
