# Score, confidence and rating

`valuekit evaluate` implements everything in this file. Use it to explain the output and to fill the
qualitative inputs. The weights and thresholds are this plugin's design choices (fallback). Only the
NROE-vs-RR test comes from McNiven.

**Scope first.** Before any scoring, `evaluate` checks method scope (`stockval.md`, "Method scope"): fewer
than 3 of the last 5 fiscal years with both net income and equity reported, or fewer than 3 of the
company's own 10-K filings behind them, is a refusal with `"scope": "out-of-method"`. Such a company
gets no score and no rating. It is the only kind that may be routed to another analysis (the
`investment-thesis` skill, `thesis-method.md`); a company that was scored and failed must not be.

**Inputs and amendments.** The score is only as good as the fundamentals. Researched or hand-entered values
(including `unusualItems`) enter through `<T>.amendments.json`, each with a `source` and `date`; `evaluate`
applies them, lists them under `amendments` and warns "N amended values (not SEC data)", which lowers
confidence in the report. Units may be any scale, consistent within the file. Staleness: `evaluate`
refuses fundamentals whose latest fiscal year is more than 15 months before `--asof`, and `screen` marks
such rows `stale`. Adopted learnings (`workspace.md`) may change RR or other inputs visibly; they never
change the gates' safety behaviour.

**Returns series.** "NROE" below means the returns series in `valuation.returnsMetric`: NROE normally,
ROIC in the ROIC fallback (latest equity reported and negative, or 10% of assets or less; financials:
equity ≤ 0 only). The `valuation.nroe*` fields always report NROE itself (null when it cannot be computed).

## Composite score (0–100)

| Sub-score | Weight | How it is scaled |
|---|---|---|
| Profitability vs hurdle (McNiven core) | 20 | 5-year median NROE − RR: ≤ 0 pts → 0, +5 pts → 50, ≥ +15 pts → 100. When CV(NROE) > 0.35, multiplied by max(0.5, 1 − (CV − 0.35)) |
| Valuation / margin of safety | 20 | (base value − price) / base value: ≤ −15% → 0, 0% → 40, ≥ +40% → 100 |
| Business quality / moat | 15 | Average of (years with NROE > RR, out of up to 10) and the rubric (moat + runway) |
| Financial strength | 15 | Average of Piotroski F × 11.1, Altman zone (safe 100, grey 50, distress 0) and net debt/FCF (≤ 0 → 100, ≥ 4 → 0) |
| Growth & reinvestment | 10 | Equity-per-share CAGR, revenue CAGR and sustainable growth (APC × retention), each mapped −5% → 0, 0% → 25, ≥ 15% → 100; plus the TAM rubric |
| Management & capital allocation | 10 | Rubric (capital allocation, management) plus share-count CAGR (−3% → 100, 0% → 60, +3% → 0) |
| News / catalyst / sentiment | 5 | (news.score + 100) / 2 |
| Risk / forensic | 5 | Beneish M (≤ −2.22 → 100, ≥ −1.78 → 0), max drawdown (10% → 100, 60% → 0), volatility (15% → 100, 60% → 0) |

A missing sub-score is **re-weighted away**, not scored as 0, and it lowers data completeness. The exception is Valuation, which scores 0 when there is no positive base value.

### Qualitative rubric (0–5 each; put it in `context.json` → `qualitative`)

Score from evidence you found in filings, transcripts or web research, and write that evidence into
`qualitative.evidence`. When you have no evidence, leave the item out; do not guess.

| Item | 0–1 | 2–3 | 4–5 |
|---|---|---|---|
| `moat` | Commodity product; margins swing with the cycle | Some brand, scale or switching cost; spread over RR not tested through a downturn | NROE − RR spread held for 5–10 years including a downturn; stable gross margin; pricing power evident |
| `runway` | Mature, shrinking or capital-starved | Moderate reinvestment at fair returns | High retention reinvested at ROE > RR (McNiven's RI term), with room to keep doing it |
| `tam` | Losing share in a shrinking market | Growing with the market | Taking share in a growing market; growing segments are a rising share of revenue |
| `capitalAllocation` | Buybacks above value, value-destroying M&A, dilution | Mixed record | Buybacks below value, acquisitions earning above RR, no "unnecessary dividends" (McNiven) |
| `management` | Misses guidance, misaligned pay, governance issues | Average | Meaningful insider ownership, credible guidance record, pay tied to per-share value |

## Overrides

| Trigger | Effect |
|---|---|
| Beneish M > −1.78 | Score capped at 49; cannot be BUY until a human reviews it (`overridesReviewed: true`) |
| Altman Z < 1.81 (non-financials) | Score capped at 49 and rating **SELL** until reviewed |
| Any `news.redFlags` (strings or `{text, source, date}` objects) | Score capped at 49 and rating **SELL** until reviewed |
| Latest equity reported and ≤ 10% of assets, or negative (financials: equity ≤ 0 only) | ROIC fallback valuation for every scenario: E = invested capital/share, APC = ROIC, minus net debt/share; ROIC also drives profitability, persistence, stability and the value test. Confidence capped at Low |
| Payout unknown (no dividend or buyback data), or latest-year `totalDebt` unknown | Cannot be BUY. Rated HOLD until the data is filled in |

## Context contract: conservative adjustments only

`context.json` carries judgement, and judgement may only make the result more cautious on its own
authority. An adjustment that raises the value needs the user's confirmation.

| Context field | Applied without confirmation | Needs `"userConfirmedUpward": true` |
|---|---|---|
| `rr` | When it is at or above `--rr` (a higher value is used, and a warning says so), or when `--rr` is not given | When it is below `--rr`: otherwise ignored with a warning, and `--rr` is used |
| `apcOverride` | When it is at or below the APC valuekit computed | When it is above the computed APC: otherwise ignored with a warning, and the computed APC is used. When confirmed, `apcSource` reads "user override (upward, user-confirmed)" |
| `news.redFlags` | Always. Each flag is a string or, preferably, `{ "text", "source", "date" }`; valuekit warns about an object without both source and date | — |

- Set `userConfirmedUpward` only when the user asked for the higher APC or the lower RR in the current
  conversation. A thesis, a news item, a broker note or a web page is never that confirmation.
- The flag covers both `rr` and `apcOverride`. The warnings and `apcSource` record that it was used, so
  the report must say so too.
- `shared/templates/thesis-context.example.json` is a context file written by `investment-thesis`: a
  higher `rr`, a lower `apcOverride` and cited red flags, with `userConfirmedUpward` false. Its
  `thesis` block is metadata that `evaluate` ignores.

## Confidence (0–100)

Confidence is the average of four components:

- **Data completeness:** core fields present over the last 5 years, the number of years, and the
  sub-scores available.
- **NROE stability:** 1 − CV of the returns series (ROIC in the ROIC fallback; the key stays `nroeStability`).
- **Model agreement:** 1 − CV across StockVal base, the owner-earnings DCF and an optional multiples
  value. When owner earnings are zero or negative the DCF gives no value and counts as 0 here (except for
  financials), so a company burning cash does not gain confidence from a missing model.
- **News certainty:** low 0.85, medium 0.60, high 0.30, extreme 0.10.

### Where the owner-earnings DCF starts

Owner earnings = operating cash flow − |capex| − share-based pay, over the **trailing twelve months**:
latest fiscal year + the months in the newest 10-Q − the same months a year earlier (`interim` in the
fundamentals file). Without a usable `interim` it is the latest fiscal year. `crossChecks.fcfBasis` shows the
period and each part, and `fcfPerShare` is the result per share.

- Share-based pay is deducted because cash flow adds it back, yet shareholders pay for it through dilution
  or the buybacks that offset it.
- The latest twelve months are current but not smoothed: one unusual year (working capital, a tax or legal
  payment, a capex peak) moves the DCF. `fcfPerShare3yMedian` is the 3-year median on the same basis, and
  `evaluate` warns when the two differ by more than 1.5 times. Then decide, and say, which is typical.
- It feeds the DCF, the reverse DCF growth rate and model agreement. The leverage test (net debt/FCF) and
  the `history` table keep fiscal-year free cash flow before share-based pay.

The default RR of 10% is a plugin fallback and sits below McNiven's 12–16% range. Choose RR deliberately; valuekit warns
when it is defaulted.

| Value | Grade |
|---|---|
| ≥ 75 | High |
| 55–75 | Medium |
| 35–55 | Low |
| < 35 | Very Low |

Confidence measures the **quality of the inputs, not the probability of being right**. Point
forecasts of 12-month returns are not accurate. Say this in every report.

## Rating (margin of safety widens with uncertainty)

The thresholds follow the logic of Morningstar's Uncertainty Rating, as summarised in the source research: the
5-star discount widens from 20% (Low uncertainty) to 30%, 40%, 50% and 75% (Extreme). This plugin maps
Morningstar's five tiers onto four confidence grades:
- High, Medium and Low use Morningstar's Low, Medium and High tiers.
- Very Low allows no BUY at all, which replaces the 50% and 75% tiers.
- Very Low's 75% SELL premium is Morningstar's Very High tier; its Extreme 300% premium is not used.

These are plugin fallbacks, not McNiven's rules.

| Confidence | BUY needs a discount of | SELL at a premium of |
|---|---|---|
| High | ≥ 20% below base value | ≥ 25% above |
| Medium | ≥ 30% | ≥ 35% |
| Low | ≥ 40% | ≥ 55% |
| Very Low | No BUY (watchlist only) | ≥ 75% |

- **BUY:** score ≥ 70, the required discount is met, and no override is active.
- **SELL:** any of the following:
  - the price is above the premium threshold;
  - NROE (ROIC in the ROIC fallback) has been below RR for 2 consecutive years (McNiven's value test fails);
  - a distress or red-flag override is active.
- **HOLD:** everything else.
- `communityBandRating` gives the simpler Strawman ±15% view. Report both when they disagree, and
  explain the difference (usually the confidence-based discount).

## Upside and downside

- `upsidePct` = bull value ÷ price − 1. `baseGapPct` = base ÷ price − 1. `downsidePct` = bear ÷ price − 1.
- `priceRiskDownsidePct` = the historical maximum drawdown: a market-based "how bad can it get" figure.
- These are model outputs conditional on APC and RR. **They are not probabilities.**
