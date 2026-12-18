# Value screen — {universe} · {asOf}

RR {rrDefault} (overrides: {list}) · price band {band} · {N} screened → **{shortlist} shortlist**, {watchlist} watchlist, {rejected} rejected, {outOfMethod} out-of-method
Fundamentals: {EDGAR / web}, fetched {date} · Prices: Alpaca {feed} snapshot {timestamp}

## Shortlist (passed every gate and trades ≥ {band} below StockVal value) → run company-value-evaluator

| # | Ticker | NROE 5y median | CV | Yrs > RR | StockVal | Price | Margin of safety | F | Z | M | Greenblatt | Flags |
|---|---|---|---|---|---|---|---|---|---|---|---|---|

## Watchlist (quality passes; price not yet low enough)

| Ticker | NROE median | StockVal | Price | Buy-below price (StockVal × {1 − band}) | Warnings |
|---|---|---|---|---|---|

## Rejected

| Ticker | Reasons |
|---|---|

## Out of method (outside StockVal's scope: not valued, not rated)

Too short a record (fewer than 3 of the last 5 years with net income and equity) or fewer than 3 of the company's own 10-K filings, e.g. a recent IPO. Only these may be routed to another kind of analysis; rejected names failed a gate and are not re-routed.

| Ticker | Reasons |
|---|---|

## News / filing flags (shortlist and watchlist)

| Ticker | Class | Item | Effect |
|---|---|---|---|

*Gates other than NROE > RR (McNiven) are mainstream fallbacks: Piotroski, Altman, Beneish, persistence, leverage. A screen is a research shortlist, not a recommendation. Educational, not financial advice.*
