# SwingTrade AI Scanner verification

## Diagnosis

The active Scanner called `POST /api/scan/advanced` for technical candidates and `POST /api/scan/advanced/detail` for company evidence. The detail endpoint returned a fixed `NOT VERIFIED` result and converted provider errors to null. The browser ranked on technicals and volume only and displayed a fixed full-verification failure message. The Scanner had no AI request, response validation, or verification record. Its shared instrument importer accepted only the type `EQ`, which left out BSE equity groups such as `A` and `B`.

## Changes

- The Scanner loads Upstox’s current instrument master, validates the exchange, share ISIN, and cash-equity group, and paginates the eligible universe. It applies the existing configurable price, liquidity and history filters. Dual listings remain separate by exchange. A scan in progress reports coverage and the number of missing candle histories.
- Each technical match receives independent daily and weekly calculations, dated financial evidence, a 90-day news and disclosure review, and an AI review when the required evidence is available. The quote uses the listing’s actual last trade timestamp. Weekly indicator timestamps reflect the broker’s bar timestamp and the current unfinished week is excluded.
- The report shows each check independently, with exact source errors and fields. Upstox fundamentals retain reporting periods. Free cash flow requires observed operating cash flow and capital expenditure for the same period. Upstox’s full income statement is annual even when the summary request is quarterly, so the Scanner uses a separate filing for quarterly EPS. The shareholding parser uses the dated aggregate pledge flag from the NSE XBRL when available.
- The Scanner checks NSE and BSE announcement endpoints. For BSE it uses the cash listing’s exchange code and verifies the code returned with each filing. NSE company announcements may carry a pre-split ISIN, so the parser checks both the exchange symbol and the issuer identifier. Media reports are identified as independently unconfirmed. A timestamped source coverage statement is required to count a source as checked when it returns zero articles.
- The server validates the AI output against the three evidence sections and rejects citations that do not exist in the corresponding section. The overall status is calculated from independently obtained data and error states. The status precedence is processing error, outdated evidence, complete verification, partial evidence, and unavailable evidence. The SQLite record stores evidence, issues, and the AI model and review timestamp against exchange, symbol, ISIN, and broker.
- The browser ranks all reviewed technical matches and displays the highest ten across the early-stage and confirmed sections. The ranking is a screening score. Technical rules award five points each for a higher low, bullish divergence, a breakout, close above EMA 20, positive MACD histogram, RSI above 50, weekly close above EMA 20, and daily close above EMA 50. Fundamentals award three points per qualifying positive earnings, profitability, cash flow, balance-sheet, pledge or sector-relative P/E check. Volume gets up to ten points from the most recent completed day relative to the preceding 20 sessions. Each unique official disclosure from a completed source gives two points up to ten. An exchange benchmark and sector benchmark above their respective 20-session averages contribute five points each. Missing or stale evidence earns no corresponding points. The score measures the configured rules and has no confidence or win-rate interpretation.

## Deployment settings

Use the existing Upstox OAuth connection for quotes and company fundamentals. Set `OPENAI_API_KEY` on the backend and optionally set `SCANNER_OPENAI_MODEL` (default `gpt-4o-mini`). On a durable host, point `SCANNER_REPORT_DB` to a writable persistent path. The default SQLite file is local to the runtime in `/tmp`. `SCANNER_SECTOR_INDICES` can map Upstox company-profile sector names to Upstox NSE index names, for example `{"Refineries":"Nifty Oil & Gas"}`. The report identifies unmapped sectors.

The built-in Upstox news endpoint covers seven days. Configure `SCANNER_NEWS_URL` and optionally `SCANNER_NEWS_KEY` for full media, investor-relations and regulator checks and as a fallback for blocked NSE/BSE disclosure endpoints. The HTTPS connector receives `symbol`, `exchange`, `isin`, `from` and `to`. It echoes the three identity fields and returns a `channels` object with entries named `media`, `nse`, `bse`, `investor_relations` and `regulator`. Each successful entry has matching `from` and `to` dates and an `items` list. Each item provides `title`, `source`, `url`, `publication_date`, and optional `event_date` and `summary`. A failed channel returns `error`. Official archive entries must link to the relevant source.

Configure `SCANNER_FILINGS_URL` and optionally `SCANNER_FILINGS_KEY` for missing normalized filing facts. The HTTPS connector receives and echoes `symbol`, `exchange`, and `isin`. It can return `quarterly_eps`, `annual_capex`, `annual_debt` and `promoter_pledging`. A fact contains `value`, an ISO `period`, `source` and an HTTPS filing `url`. Monetary facts also contain `units`. EPS uses `INR per share` and monetary statement rows use the same units as the provider statement, such as `crore`. Promoter pledging is a reported boolean.

## Validation

The live instrument master returned 3,228 eligible NSE listings and 4,966 eligible BSE listings under the Scanner’s group and ISIN filters.

Public market-data and NSE filings were tested with RELIANCE, TCS, INFY, HDFCBANK and SBIN. Independent calculations matched the Scanner’s EMA 9/20/50/200, RSI, MACD and signal, ADX and ATR on all ten daily and weekly data sets. The live report test independently matched the prior 20-bar average volume, support and resistance. NSE filing links and publication dates came directly from the exchange. The latest tested shareholding period was September 30, 2026. Reports were stored by exchange, symbol, and ISIN.

| Listing | Daily bars | Weekly bars | NSE announcements |
| --- | ---: | ---: | ---: |
| NSE:RELIANCE | 489 | 272 | 42 |
| NSE:TCS | 489 | 272 | 37 |
| NSE:INFY | 489 | 272 | 33 |
| NSE:HDFCBANK | 489 | 272 | 39 |
| BSE:SBIN | 489 | 272 | 27 |

Upstox returned HTTP 401 with code `UDAPI100050` for protected endpoints without an authenticated session, and a direct public probe of the BSE announcements endpoint returned HTTP 403. The live environment had no AI API credentials or configured archive or filings connector. Live authenticated financial statement retrieval, BSE announcement coverage, a successful OpenAI verification, and a market-wide screening run remain unverified. The failure paths kept test reports out of verified status.

Run the automated status and AI citation tests with `python -m unittest discover -s tests`. The Python modules compiled, the Scanner JavaScript passed `node --check`, and `git diff --check` passed.

### Provider references

- [Upstox Historical Candle Data V3](https://upstox.com/developer/api-documentation/v3/get-historical-candle-data/)
- [Upstox Income Statement](https://upstox.com/developer/api-documentation/get-income-statement/)
- [Upstox Share Holdings](https://upstox.com/developer/api-documentation/get-share-holdings/)
- [Upstox News](https://upstox.com/developer/api-documentation/get-news/)
- [SEBI Depository Services and ISIN structure](https://investor.sebi.gov.in/pdf/reference-material/ppt/PPT-7%20Depository%20Services.pdf)

## Research and recommendation engine

The Scanner now discovers candidates using a prior decline, confirmed swing pivots, price recovery, support rejection and divergence. The report adds completed weekly confirmation, structural breaks and retests, volume, directional indicators, and pattern signals gated by an observed closing-price confirmation. Daily and weekly values derive from broker candles. Relative strength compares stock and benchmark returns across 21 matching dates. Delivery is displayed when a dated source supplies it.

The 35/30/15/10/10 ranking uses structural facts, financial quality and trends, volume/price evidence, material confirmed events, and relative strength. Sector-specific profitability, capital, and asset-quality evidence replaces the industrial cash-flow and interest-coverage tests for financial companies. The AI answers twelve research questions with evidence identifiers and may reject a candidate. The report distinguishes the AI assessment from the final decision. A server-side gate requires completed source checks, acceptable business evidence, a recent or verified closing quote for a buy, and adequate after-cost trade economics. Critical verified governance issues, invalidated structure, missing evidence, and negative AI decisions exclude a listing from the ranked table. Recent rejected reports retain the reason.

Price targets use observed overhead swing highs. Stops sit below established swing support with a quarter-ATR buffer. Quantity is capped by both cash and configured risk. The first target must offer 2:1 after estimated costs. A confirmed reversal at more than one ATR above its trigger becomes a pullback candidate. Closing prices are marked as conditional for the next session. Gaps can exceed planned risk. The initial UI inputs are ₹100,000 capital, 1% risk and 25 bps round-trip costs, and are editable in Scanner filters.

The filings connector remains an external dependency. It must supply a dated `governance` packet with `period`, `source`, `url` and `value`. The value holds a boolean `critical_open`, a source-backed `summary`, and `topics` including `auditor`, `related_party`, `regulatory`, `litigation` and `older_unresolved`. Financial companies additionally require a dated `sector_metrics` packet that identifies the `kind` (`bank`, `nbfc` or `insurance`), actual sector-specific `measures` and the three sourced boolean assessments `capital_position_acceptable`, `asset_quality_acceptable` and `profitability_acceptable`. The same contract accepts optional `valuation_history`, `delivery` and `upcoming_events` packets, with dates and filing links. Market and sector benchmark mappings are required for a fully verified recommendation. Production needs live Upstox, OpenAI and disclosure/filings access to validate a positive recommendation end to end.

### Research validation

RELIANCE, TCS, INFY, HDFCBANK and BSE:SBIN were tested using 489 completed daily and 272 completed weekly Upstox candles per listing. Independent calculations matched EMA 200, 20-session relative volume and median turnover. Breakout outputs were checked against observed prices and volume thresholds. Dated NSE announcements were retrieved for all five. The last tested daily candle was November 27, 2026. The test environment lacked an authenticated Upstox session, OpenAI key and archive/filings connector access. A live positive recommendation and a full-market run were unavailable. Seven automated tests covered AI citation rejection, verification status, structure, benchmark date matching, risk sizing, governance exclusion, avoiding overextended entries and insufficient risk/reward.
