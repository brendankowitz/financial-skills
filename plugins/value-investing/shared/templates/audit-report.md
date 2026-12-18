# Portfolio diversification audit — {account} · {asOf}

{N} holdings · ${invested} invested · ${cash} cash ({cashPct}) · data: Alpaca positions {timestamp}, {weeks} weeks of weekly bars

## Scorecard

| Rule | Value | Threshold | Status |
|---|---|---|---|

**Headline:** {2–3 sentences: the biggest diversification gap and what fixes it}

## Concentration

- HHI {hhi} · effective N {effectiveN} (vs {N} holdings)
- Top weights: {...}
- Sectors: {...}

## Risk

| Metric | Value |
|---|---|
| Volatility (model / historical) | |
| Max drawdown | |
| Sharpe / Sortino | |
| Beta / tracking error vs {benchmark} | |
| Average pairwise correlation | |
| Diversification ratio | |

**Risk contributions** (names whose share of risk exceeds 2× their weight are flagged):

| Symbol | Weight | % of risk | Ratio |
|---|---|---|---|

## Value overlay

Weighted evaluator score {weightedScore} · {weightInSellRated} of weight in SELL-rated names · {unrated} names unrated (run company-value-evaluator)

## Speculation sleeve (SPECULATIVE: held on a thesis, not on a StockVal rating)

Sleeve at cost {costPct} (cap {speculationCap}) · at market {marketPct} (ceiling {speculationCeiling}) · room for new money ${capacityAtCost}, at most ${maxNewNameAtCost} in a new name

| Symbol | Cost | % at cost (cap {speculationNameCap}) | Market value | % at market | Thesis (`theses/…`) | Thesis expires | Retro due |
|---|---|---|---|---|---|---|---|

{breaches, or "no breaches"} {or "No sleeve holdings."}

A confirmed sleeve trim or exit, like every confirmed sell, is followed by a retrospective on the sleeve buy's and the thesis's prediction records.

## Proposed trades — PROPOSAL, NOT EXECUTED

| Side | Symbol | Notional | ≈ Qty | Reason | Tax / wash-sale notes |
|---|---|---|---|---|---|

**After the trades:** {holdings} holdings · effective N {effectiveN} · max weight {maxWeight} · max sector {maxSector}

{Gaps the trades cannot fix, e.g. "only 12 names: add ~38 from value-candidate-screener to reach the 4% cap"}

## Assumptions & limits

Band ±{band} relative, checked every 2 weeks · cap {cap} · sector cap {sectorCap} · Ledoit-Wolf shrinkage {shrinkage} · cost basis is aggregate (no lot detail) · risk model excludes {names with less than about a year of bars, or "no names"}

*Educational output, not financial or tax advice. Trades are proposals for the Alpaca paper account and are placed only if you confirm them explicitly.*
