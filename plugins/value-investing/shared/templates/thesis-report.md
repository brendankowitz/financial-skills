Conflict of interest: {this analysis was written by {model}, developed by {developer}, which is {relationship} {company}. Treat it with more scepticism than an independent analysis. | none identified ({model}, developed by {developer}; checked {date}).}

# {TICKER} — {Company name}: investment thesis (SPECULATIVE)

> **SPECULATIVE · not a valuation · no rating.** This company is outside StockVal's scope: {methodScope reasons}.
>
> Written {asOf} · **Expires {expiry date}** ({next 10-Q/10-K expected {date} | 90 days}, whichever is first) · Price ${price} ({source, timestamp}) · Listing: {exchange, status} ({Alpaca `get_asset`, date})
>
> Prediction record: `predictions/{TICKER}-{asOf}-t1.json` (`reviewBy` {expiry date}) · Research notes: `research/{TICKER}/`

**In one paragraph:** {what the price requires, the scenario that has to happen for it, the probability range of permanent loss, and the first kill criterion to watch}

## What the company has reported (`valuekit facts`, {fetchedAt})

| Figure | Value | Period | Form · filed · accession |
|---|---|---|---|
| Revenue (latest period / annual) | | | |
| Revenue growth (year on year) | | | |
| Net income | | | |
| Operating cash flow − capex | | | |
| Cash · total debt | | | |
| Shares outstanding (all classes) | | | |
| Cash runway (estimate) | {months} months | {basis and caveats} | |

Filing history: {own 10-Ks} 10-K · {n} 10-Q · S-1 {date} · 424B4 {date} · {n} 8-K (first/last dates)

## What the price requires you to believe (`valuekit implied`)

Inputs: price ${P} × {N} shares − net cash {C} = enterprise value {EV}; RR {rr}; terminal year {N} at {multiple}× free cash flow.

- Free cash flow needed in year {N}: **{required.freeCashFlow}** ({per share}; {yield} of today's market value). Today: {fcfNow}.
- As revenue: {requiredRevenue} at a {margin} margin, {multiple}× today's, {impliedRevenueCagr} a year. {Or: at {g} growth, a {requiredFcfMargin} margin.}
- For scale: {a cited comparable's actual revenue / free cash flow, with source and date}

| RR \ years | 7 | 10 | 15 |
|---|---|---|---|
| {rr − 2 pts} | | | |
| {rr} | | | |
| {rr + 2 pts} | | | |

*This is arithmetic on the price. It is not an estimate of what the company is worth.*

## Research

| Dimension | Finding | Source · retrieved | What would change it |
|---|---|---|---|
| Industry structure and pricing power | | | |
| Regulation and its direction | | | |
| Geopolitics (export controls, supply chain, government dependence) | | | |
| Capital needs | | | |
| Dilution | | | |
| Cash runway | | | |
| Governance (share classes, control, float) | | | |
| Customer and partner concentration | | | |

**Unverified (leads only, not relied on):** {claims that could not be confirmed against a primary source, or "none"}

## Scenarios

Base rate: {reference class} — {what the cited study or data shows} ({source, retrieved {date}}).

| Scenario | What happens | Terminal-year drivers (ranges, sourced) | Value per share (range) | Probability (range) | Moved from the base rate because |
|---|---|---|---|---|---|
| {name} | | | ${low}–${high} | {low}–{high}% | |

**Probability of permanent loss: {low}–{high}%** ({the scenarios it covers})

Working: {scenario enterprise value = EV × scenario FCF ÷ required FCF; + net cash; ÷ scenario share count, for each end of each range}

*No expected value is given: the ranges are too wide for one number to mean anything. Probabilities are judgement anchored to the base rate above, not measurements.*

## Lock-up and dilution calendar

| Date or trigger | Event | Shares (and % of float) | Source (filing, section) |
|---|---|---|---|

## Signposts (what would show a scenario is unfolding)

| Claim | By | Metric and threshold | Source to check | Points to scenario |
|---|---|---|---|---|

## Kill criteria (any one ends this thesis)

| Claim | By | Metric and threshold (the claim is that this is **not** met) | Source to check |
|---|---|---|---|

## Sizing and next steps

- This report does not size a position and proposes no trade. A position, if any, belongs to the
  **speculation sleeve**: at most {speculationNameCap} of the portfolio at cost per name and
  {speculationCap} for the whole sleeve (`portfolio-diversification-audit`; sleeve capacity now: {capacityAtCost | "run the audit"}).
- Re-check on {next signpost date}. On **{expiry date}**, or when a kill criterion is met, a retrospective
  is due (`retros/{date}-{TICKER}.md`); then rewrite from fresh sources. Do not extend.

## Sources

| # | Document | Date of document | Retrieved | Research note | Used for |
|---|---|---|---|---|---|

*SPECULATIVE analysis for education, not financial advice, not a valuation and not a recommendation to buy or sell. Brian McNiven's StockVal method cannot value this company, and by his rule capital deployed without a calculated value is speculation. Thesis expires {expiry date}.*
