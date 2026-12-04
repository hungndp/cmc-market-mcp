# Fixtures

Recorded-**shaped** sample responses for the CoinMarketCap Pro API, used by
the offline demo (`demo/demo_agent.py --fixtures`), the test-suite, and the
server's `--fixtures` mode.

These files are *samples modelled on the public API schema* — same envelope
(`status` + `data`), same field names — so everything downstream behaves
exactly as it does against the live API. The numbers are illustrative, not
scraped production data; new-listing projects in particular are fictional
samples. In fixture mode every tool result is labelled
`"source": "fixture sample data"` so nobody mistakes them for live quotes.

| File | Endpoint it stands in for |
| --- | --- |
| `quotes_latest.json` | `GET /v1/cryptocurrency/quotes/latest` |
| `listings_new.json` | `GET /v1/cryptocurrency/listings/new` |
| `trending_latest.json` | `GET /v1/cryptocurrency/trending/latest` |
| `gainers_losers.json` | `GET /v1/cryptocurrency/trending/gainers-losers` |
| `global_metrics.json` | `GET /v1/global-metrics/quotes/latest` |
| `fear_and_greed_latest.json` | `GET /v3/fear-and-greed/latest` |
| `fear_and_greed_historical.json` | `GET /v3/fear-and-greed/historical` |
