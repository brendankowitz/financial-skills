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
| `speculationCap` | 0.05 | Speculation sleeve: all sleeve names together at most 5% of the portfolio **at cost** |
| `speculationNameCap` | 0.01 | Speculation sleeve: each name at most 1% of the portfolio **at cost** |
| `speculationCeiling` | 0.10 | Speculation sleeve: trimmed back when it exceeds 10% of the portfolio **at market value** |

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

## Short price history

A name needs at least 27 bars spanning at least 330 days to enter the risk model (covariance,
correlation, risk contributions, volatility). A name with less, such as a recent IPO, is **excluded
from the risk model with a warning** ("less than ~1 year of bars - excluded from risk model"); it still
counts in weights, concentration, sector and industry caps, the sleeve checks and the trades. The risk
figures then describe the rest of the portfolio, so say which names they leave out. A name that only
just qualifies shortens the common window used for every name: if the report warns about a short
window, say which holding caused it.

## Speculation sleeve

Some holdings cannot be valued by StockVal at all: out-of-method companies held on an
`investment-thesis` (`thesis-method.md`). They do not belong among the core holdings, which are
selected and removed by valuation, so they live in a small, separately capped sleeve. The sleeve is
this plugin's rule (fallback); by McNiven's own rule capital deployed without a calculated value is
speculation, and the label says so.

A holding joins the sleeve with `"sleeve": "speculative"` in `portfolio.json`. valuekit labels it
**SPECULATIVE** everywhere it appears.

| Rule | Measured | Effect |
|---|---|---|
| Sleeve cap, `speculationCap` (5%) | Sum of sleeve `costBasis` ÷ total portfolio value (holdings plus cash) | Above it: breach reported, no new sleeve buys |
| Name cap, `speculationNameCap` (1%) | Each sleeve holding's `costBasis` ÷ total portfolio value | Above it: breach reported, do not add to that name |
| Ceiling, `speculationCeiling` (10%) | Sleeve market value ÷ total portfolio value | Above it: valuekit proposes trims back to the ceiling, largest overweight first |

- **At cost on the way in, at market on the way out.** The caps limit how much money is put at risk;
  a sleeve name that rises is allowed to run until the whole sleeve passes the ceiling. A breach of an
  at-cost cap is reported but does not by itself produce a sale.
- **Never averaged down.** valuekit never proposes buying a sleeve name: not on a band breach, not
  after a price fall, not with leftover cash. A new sleeve purchase is a separate decision that needs
  a current (unexpired) thesis and must fit `speculation.capacityAtCost` and
  `speculation.maxNewNameAtCost`.
- **Outside the core rules.** Sleeve holdings are left out of `targetN`, the position cap and floor,
  `tiltByScore`, the unrated count and `sellRatedMax`. A `rating` or `score` on a sleeve holding is
  ignored with a warning. Core target weights are computed on what is investable outside the sleeve.
- **Inside the sector and industry caps.** A speculative software company is still software: sleeve
  holdings count toward `sectorCap`, `industryCap`, HHI and effective N.
- **Trims.** Above the ceiling, each sleeve name's overweight is its market value above an equal share
  of the ceiling; the largest is trimmed first until the sleeve is back at the ceiling. A trim smaller
  than `minTradeNotional` is skipped with a warning. Trim trades carry `"sleeve": "speculative"`.
  A confirmed sleeve trim or exit, like every confirmed sell, is followed by the mandatory retrospective
  (`workspace.md` section 7) on the name's thesis and sleeve-buy prediction records.
- **Missing cost basis.** The at-cost caps then use market value for that holding, with a warning.
- **Unknown label.** A `sleeve` value other than `speculative` (or `core`) is treated as core, with a
  warning.

The output always has a `speculation` block: `costPct`, `marketPct`, the three caps,
`capacityAtCost` (the cash that can still go into the sleeve: the lesser of the room under the cap at
cost and the room under the ceiling at market, never below 0), `maxNewNameAtCost` (the most a new name
may take), `names[]` and `breaches[]`. The three sleeve checks appear in the `scorecard` only when the
sleeve has holdings.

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
2. Trim the speculation sleeve to its ceiling, if it is above it.
3. Trim core names above their band to the band edge.
4. Buy core names below their band, up to the edge, most underweight first, funded by cash and the
   proceeds of steps 1–3.
5. Route leftover cash to core underweights, toward target. Sleeve names are never bought.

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
