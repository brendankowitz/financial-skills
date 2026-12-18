# Portfolio diversification and rebalancing rules

The evidence behind `valuekit portfolio`. The defaults are this plugin's recommendations (fallback),
not McNiven's rules: his diversification chapter could not be verified.

## Evidence

- **1/N is hard to beat.** DeMiguel, Garlappi and Uppal (2009) tested 14 optimisation models on seven
  datasets, and none beat equal weighting consistently out of sample. With 25 assets, sample
  mean-variance needs about 3,000 months of data to win. So default to equal weight or capped weights.
  Use covariance only with shrinkage (Ledoit-Wolf, as implemented here) and for *diagnostics*, not
  return-seeking optimisation.
- **How many stocks.**
  - Evans and Archer (1968): most of the variance reduction is achieved by 8–10 stocks.
  - Statman (1987): at least 30–40 stocks.
  - Campbell, Lettau, Malkiel and Xu (2001): rising idiosyncratic volatility means comparable
    diversification "required almost 50 stocks".
- **Skewness.** Bessembinder (2018): only about 4% of US stocks (1926–2016) created all net wealth.
  Concentrated portfolios mostly risk *missing the winners*, a risk that variance-based stock counts
  understate.
- **Rebalancing.**
  - Vanguard (2010): monthly, quarterly and annual rebalancing give similar risk-adjusted returns.
  - Daryanani (2008): 20% relative bands checked every two weeks added about 62 bp with fewer trades.
  - Vanguard (2024): favours daily-monitored threshold policies.
  - "Volatility harvesting" gains are small after costs. Present them as possible, not promised.

## Defaults ("extreme diversification")

| Setting (`portfolio.json` → `settings`) | Default | Rule |
|---|---|---|
| `targetN` | 50 | ≥ 50 holdings (aim for 75–100 for a value tilt); fail below 30 |
| `capMultiple` | 2 | Position cap = 2 × (1 / targetN), i.e. 4% at N = 50 |
| `band` | 0.20 | Trade only when a weight leaves target × (1 ± 20%); trade **to the band edge**, not to target |
| `sectorCap` | 0.25 | No GICS sector above 25% |
| `industryCap` | 0.15 | No industry above 15% |
| `minSectors` | 8 | At least 8 of 11 GICS sectors |
| `maxAvgCorrelation` | 0.5 | Average pairwise correlation of weekly returns (3–5 years) |
| `sellRatedMax` | 0.10 | ≤ 10% of weight in SELL-rated names |
| `tiltByScore` | false | When true, target weights tilt from 0.5× to 2× by evaluator score (valuation for *tilts*, diversification for *sizing*) |
| `riskFreeRate` | 0.04 | For Sharpe and Sortino; take it from FRED |
| `cashReservePct` | 0 | Cash to hold back from rebalancing |
| `minTradeNotional` | 25 | Ignore trades smaller than this |
| `benchmark` | SPY | Beta and tracking error |

The default check cadence is **every two weeks**, as in Daryanani. Vanguard's daily monitoring was
studied on asset classes. With single stocks, a wide band matters more than the monitoring frequency:
more frequent checks are fine as long as trades fire only on band breaches.

## Metrics

| Metric | Formula | Flag |
|---|---|---|
| HHI | Σ wᵢ² | — |
| Effective N | 1 / HHI | < 0.7 × N or < 30 |
| Diversification ratio | Σ wᵢσᵢ / σₚ | < 1.4 warn, < 1.2 fail |
| Risk contribution | wᵢ(Σw)ᵢ / σₚ²; % share of variance | Any name > 2 × its weight |
| Average pairwise correlation | Mean off-diagonal sample correlation | > 0.5 |
| Volatility, max drawdown, Sharpe, Sortino, beta, tracking error | From the historical series of *current* weights | — |

## Reconciling McNiven with breadth

McNiven-style analysis is naturally concentrated. Reconcile the two by using valuation for
**selection and removal** and diversification for **sizing**:

- Hold every name that passes the screener and evaluator.
- Weight them equally, or tilt within 0.5×–2×.
- Remove a name on a **SELL rating**, not on price drift.

When there are too few names to meet the cap, the fix is *more names* from the screener, not
selling to cash.

## Proposed-trade order

1. Exit SELL-rated names.
2. Trim names above their band to the band edge.
3. Buy names below their band, up to the edge, most underweight first, funded by cash and step 1–2
   proceeds.
4. Route leftover cash to underweights, toward target.

## US tax handling (not tax advice)

- **Wash sale:** a loss is disallowed when a substantially identical security is bought within 30
  days before or after the sale. This includes purchases in IRAs and a spouse's accounts. valuekit
  flags buys of names sold at a loss in the last 30 days (`deferUntil`), and loss sales of names
  bought in the last 30 days.
  - Build `lossSales` and `recentBuys` from Alpaca `get_account_activities_by_type` with
    `activity_type: "FILL"` and `after` set to 31 days ago.
- **Taxable accounts:**
  - Prefer trimming high-basis and long-term lots, and harvest losses in overweights.
  - Widen the band for names with large embedded gains.
  - Alpaca positions show only an aggregate `cost_basis`, so lot-level selection needs the
    broker's lot report.
- **IRA / tax-deferred accounts:** taxes do not constrain trades, but the wash-sale rule still applies
  across accounts.
