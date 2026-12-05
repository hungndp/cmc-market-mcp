# Hackathon submission notes — CMC API Hackathon Round 2 (DoraHacks)

**Track:** AI Agents and Automation
**Deadline:** 2026-12-09 23:59 UTC
**Repo:** https://github.com/hungndp/cmc-market-mcp

## What was built

`cmc-market-mcp` — an MCP (Model Context Protocol) server that gives LLM
agents live CoinMarketCap market data through six tools: latest quotes,
new listings, trending coins, top gainers/losers, global metrics with a
BTC-dominance trend, and the Fear & Greed index with sentiment history.
Zero third-party dependencies; includes a scripted demo agent that prints
a full question → tool-calls → answer trace, a fixture mode that runs
with no API key, and a 32-test suite.

## Endpoints used (for the submission form)

- `GET /v1/cryptocurrency/quotes/latest`
- `GET /v1/cryptocurrency/listings/new`
- `GET /v1/cryptocurrency/trending/latest`
- `GET /v1/cryptocurrency/trending/gainers-losers`
- `GET /v1/global-metrics/quotes/latest`
- `GET /v3/fear-and-greed/latest`
- `GET /v3/fear-and-greed/historical`

**What the API helped with:** it grounds agent answers in live prices,
surfaces listings too new to exist in any model's training data, and —
via `btc_dominance_yesterday` and the Fear & Greed history — lets the
agent answer trend questions from single calls. The envelope
`credit_count` powers built-in API-spend accounting.

## Evidence of real API calls

- `docs/evidence/demo-fixtures-output.txt` — full demo trace in offline
  fixture mode (sample data, labelled as such).
- `docs/evidence/live-smoke-test.txt` — captured live run against
  pro-api.coinmarketcap.com with a real key (request paths, tool
  summaries and credit counts; the key itself never appears). Verified
  2026-12-04 on the free Basic plan: quotes, global metrics and
  Fear & Greed (latest + history) answer live; listings/new, trending
  and gainers-losers return plan error 1006 on Basic and unlock on the
  Startup tier granted to hackathon entrants — the demo degrades
  gracefully and answers from whichever tools the plan allows. The live
  run also caught and fixed two real-envelope bugs (string `"0"`
  error_code on v3 endpoints; list-shaped history payload).

## Submission status — COMPLETE (2026-12-05)

- DoraHacks BUIDL: https://dorahacks.io/build/53296 (track: AI Agents and Automation)
- X post: https://x.com/justalilgabby/status/2129105179517816870 (demo video attached, #BuildwithCMC)
- Form submitted by the account holder on 2026-12-05. Judging 2026-12-10 → 12-25, results 2026-12-30.

## Manual steps (done)

1. Register the project on DoraHacks and paste the repo + demo links.
2. Post on X about the build with the DoraHacks link, the demo video
   (`demo/demo.mp4`, a 56-second terminal recording of the fixture-mode
   demo agent) and
   #BuildwithCMC, then paste the post URL into the submission form.
