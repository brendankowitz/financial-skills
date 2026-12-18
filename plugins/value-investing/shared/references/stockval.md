# StockVal — Brian McNiven's valuation method

Use this file when you value a company, explain a value, or choose APC and RR. It separates
what is **McNiven's own** from **practitioner extensions** and **this plugin's fallbacks**. Keep
those labels whenever you present results.

## Who

Brian McNiven is an Australian private investor. He wrote *Concise Guide to Value Investing: How to Buy
Wonderful Companies at a Fair Price* (Wrightbooks/Wiley, 2008), *Market Wise* (2006) and *A Wonderful
Company at a Fair Price* (2002), and he developed the StockVal© program. The user may spell the name
"McNivan" or "Mcnivan": they mean the same person.

## The formula (McNiven)

```
V = E × [ ((APC / RR) × RI) + D ] / RR
```

| Input | Meaning |
|---|---|
| E | Equity (book value) per share |
| APC | "Adopted performance criteria". Normally the normalised ROE (NROE) over the review period, which McNiven recommends be **5 years**. It may differ from history when the outlook differs |
| RR | Required rate of return. McNiven says it "commonly sits around 12–16%". The riskier the stock, the higher the RR |
| D | The part of NROE paid out as dividends, as a % of equity (APC × payout). In Australia, fully franked dividends are grossed up by 10/7. For the US, use a gross-up of 1.0 |
| RI | APC − D, the part that is reinvested |

Special cases:
- If all earnings are paid out, V = E × APC / RR.
- If APC = RR, then V = E.
- **Core rule:** a stock is worth more than its equity per share only when NROE over the review
  period exceeds RR. Retained earnings add value only when they are reinvested above RR.

**Normalised earnings (McNiven):** reported after-tax profit with abnormal profits removed and
abnormal losses added back. NROE = normalised earnings ÷ average common equity for the year. Deciding
what is "abnormal" takes judgement. Look for asset-sale gains, impairments, litigation settlements,
restructuring charges, tax one-offs and mark-to-market swings. In `valuekit`, record each as
`unusualItems` per year (after tax, positive = a gain to remove).

**Philosophy (McNiven):**
- Value investing means buying below a *calculated* value. Capital deployed without a valuation is
  speculation.
- An analyst call that comes without a valuation is "an unjustified expression of opinion".
- Focus on growth in equity value, not earnings growth.
- Avoid "unnecessary dividends" when profits can be reinvested at a high ROE.
- Beware "dividend huggers" who buy yield without checking economic viability.
- The margin of safety is the gap between value and price, but "other factors need to be considered"
  before buying or selling.

**Not publicly verifiable:** McNiven's number of holdings, position sizing, numeric
"wonderful business" cut-offs and sell rules. Never attribute generic checklists to him, such as
"ROE > 15% for 5 years, D/E < 0.5".

## Worked example (arithmetic check)

With E = $10, APC = 20%, RR = 10% and payout 50%, D = 10% and RI = 10%.

- **RR 10%:** V = 10 × (2 × 0.10 + 0.10) / 0.10 = **$30.00**
- **RR 15%:** V = 10 × (1.333 × 0.10 + 0.10) / 0.15 = **$15.56**

A 5-point change in RR roughly halves the value. **Always show RR sensitivity.** Run
`valuekit stockval --equity 10 --apc 0.20 --rr 0.10 --payout 0.5` to reproduce the first value, and add `--rr 0.15` for the second.

## Practitioner extensions (NOT McNiven's — label them)

- **Strawman community bands.** Buy below 15% under value, hold within ±15%, and reduce above 15%
  over value. These are "illustrative". `valuekit` reports them as `communityBandRating`.
- **RR construction.** One practitioner uses the term-deposit rate (about 5% when written) plus a 3–5%
  premium: about 10% for steady businesses and 12–15% for cyclicals and small caps. Raise RR when
  earnings are less predictable. Take the current risk-free rate from FRED (3-month T-bill or 10-year
  Treasury) through web research.
- **Implied return.** Solve for the RR that makes V equal the price, then compare it with your hurdle
  (`impliedReturn`).
- **Haircut APC.** Clime/Montgomery used a "conservative" 33% ROE for a business earning 43%+.

## This plugin's scenario rules (fallback design)

| Scenario | APC | RR |
|---|---|---|
| Bear | min(lowest NROE of the last 10 years, median − 1 SD), floored at 0 | RR + 2 pts |
| Base | 5-year median NROE, haircut toward the latest year if NROE is falling (or the user's `apcOverride`) | RR |
| Bull | max(5-year median, average of the last 2 years) | RR − 1 pt (min 4%) |

Payout = the median payout over the review period. By default, payout counts **dividends plus net
buybacks**, because both leave equity. Set `payoutIncludesBuybacks: false` to use dividends only, as
McNiven's D does.

The falling-NROE haircut is this plugin's rule: when the latest NROE is below the 5-year median, the base APC
is set midway between them.

**ROIC fallback (plugin rule).** When equity/assets is 10% or less (for financials, when equity is 0 or
less), all three scenarios use:
- ROIC = EBIT × (1 − 21%) ÷ (equity + debt − cash);
- E = invested capital per share;
- APC drawn from the ROIC series by the same rules as above;
- value = StockVal(E, APC) − net debt per share.

## Where StockVal breaks (say so in reports)

- **Tiny or negative equity** from heavy buybacks, large write-offs or intangible-heavy models
  (software, brands). ROE can run to 100%+ and StockVal then overstates value. `valuekit` flags
  NROE above 60% and switches to an ROIC-based fallback when equity/assets is 10% or less. In those
  cases, rely more on the owner-earnings DCF and multiples cross-checks.
- **Financials.** Banks and insurers run on thin equity by design. NROE is still meaningful, but
  Altman Z, gross margin and debt/FCF are not.
- **Cyclicals.** The 5-year median can sit at a peak or a trough. Use 10 years and the bear case.
- **Franking.** The franking gross-up applies only to Australian companies.
