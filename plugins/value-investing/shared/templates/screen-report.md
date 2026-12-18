# Value screen — {universe} · {asOf}

RR {rrDefault} (overrides: {list}) · price band {band} · {N} screened → **{shortlist} shortlist**, {watchlist} watchlist, {rejected} rejected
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

## News / filing flags (shortlist and watchlist)

| Ticker | Class | Item | Effect |
|---|---|---|---|

*Gates other than NROE > RR (McNiven) are mainstream fallbacks: Piotroski, Altman, Beneish, persistence, leverage. A screen is a research shortlist, not a recommendation. Educational, not financial advice.*
