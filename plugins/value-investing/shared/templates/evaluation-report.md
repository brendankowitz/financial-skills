# {TICKER} — {Company name}: value evaluation

> **Rating: {BUY|HOLD|SELL}** · **Score {score}/100** · **Confidence {grade} ({value})** · Community ±15% band: {communityBandRating}
>
> Price ${price} ({price source and timestamp}) · Fundamentals through FY{latest} ({dataSource}, fetched {dataFetchedAt}) · Report date {asOf}

**Why this rating:** {ratingReasons, one or two sentences}. {If communityBandRating differs, explain the difference, usually the confidence-based discount.}

## Valuation (StockVal, McNiven) — method: {valuation.method}

| | APC | RR | Value / share | vs price |
|---|---|---|---|---|
| Bear | {bear.apc} | {bear.rr} | ${bear.value} | {downsidePct} |
| **Base** | {base.apc} ({apcSource}) | {rr} | **${baseValueUsed}** | {baseGapPct} |
| Bull | {bull.apc} | {bull.rr} | ${bull.value} | {upsidePct} |

- Equity per share ${E} · median payout {payoutMedian} ({dividends + net buybacks | dividends only})
- Margin of safety {marginOfSafety}; {grade} confidence requires {requiredDiscountForBuy} for BUY and {premiumForSell} premium for SELL
- Implied return at the current price: {impliedReturn} vs your hurdle {rr}
- Price-risk downside (historical maximum drawdown): {priceRiskDownsidePct}

**RR sensitivity (base APC):** RR {rr−2} → ${v} · RR {rr} → ${v} · RR {rr+2} → ${v}

**Cross-checks:** owner-earnings DCF ${ownerEarningsDcf} (owner earnings/share ${fcfPerShare}, {fcfBasis.period} to {fcfBasis.periodEnd}, after share-based pay; 3-year median ${fcfPerShare3yMedian}; starting growth {dcfStartingGrowth}) · reverse DCF says the price implies {reverseDcfImpliedGrowth} FCF growth · {multiples value, if used} · model agreement {modelAgreement}

## Sub-scores

| Sub-score | Weight | Score | Evidence |
|---|---|---|---|
| {name} | {weight} | {score} | {evidence + any qualitative evidence you supplied} |

## History (last 5–10 fiscal years)

| FY | NROE | Payout | Equity/sh | ROIC | D/E | FCF | Gross margin | Unusual items |
|---|---|---|---|---|---|---|---|---|

**Forensics:** Piotroski F {F}/9 · Altman Z {Z} ({zone}) · Beneish M {M} {flags}

## News & catalysts (last 90 days)

| Date | Class | Item | Source |
|---|---|---|---|

## Thesis risks & what would change the rating

- {e.g. "NROE below 10% for two years → SELL (McNiven value test)"}
- {e.g. "Price below ${base × (1 − required discount)} → BUY if the score holds ≥ 70"}
- {red flags, overrides, data gaps}

## Assumptions, sources & limits

- RR {rr}: {how it was chosen, e.g. "10-yr Treasury 4.3% + 5.7% premium (steady business)"}
- Normalisation: {unusual items removed, with filing references} {or "none supplied: NROE = reported ROE"}
- Sources: {EDGAR / web URLs / Alpaca tools}
- Warnings: {valuekit warnings}
- Method: StockVal formula, NROE, 5-year review period and RR range are Brian McNiven's. Score weights, gates, scenario rules and confidence bands are this plugin's mainstream fallbacks. Rating thresholds follow Morningstar's uncertainty-band logic.

*Educational analysis, not financial advice. Values are conditional on APC and RR assumptions and are highly sensitive to RR. Confidence describes input quality, not the probability of being right.*
