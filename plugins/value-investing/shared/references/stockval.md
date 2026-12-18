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
- If APC ≤ 0, valuekit sets V = 0 (plugin rule). The formula itself would multiply two negatives in (APC / RR) × RI and report a loss-making business as valuable.
- **Core rule:** a stock is worth more than its equity per share only when NROE over the review
  period exceeds RR. Retained earnings add value only when they are reinvested above RR.

**Normalised earnings (McNiven):** reported after-tax profit with abnormal profits removed and
abnormal losses added back. NROE = normalised earnings ÷ average common equity for the year. Deciding
what is "abnormal" takes judgement. Look for asset-sale gains, impairments, litigation settlements,
restructuring charges, tax one-offs and mark-to-market swings. In `valuekit`, record each as an
**amendment** (`field: "unusualItems"`, per fiscal year, after tax, positive = a gain to remove, with a
`source` and `date`) in `<T>.amendments.json` beside the fundamentals file; `evaluate` and `screen` apply
it automatically and report it as "amended values (not SEC data)". Never edit the fetched file. Use the
file's own unit (EDGAR is raw USD; a manual file may use millions, consistently for money and shares).
`context.unusualItems` still works but is deprecated. `screen` also marks a company whose latest fiscal
year is more than 15 months old as `stale` (not ranked), like `evaluate`'s refusal.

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

**ROIC fallback (plugin rule).** When the latest equity is **reported** and is zero or negative, or (for
non-financials) 10% of total assets or less, all three scenarios use:
- ROIC = EBIT × (1 − 21%) ÷ (equity + debt − cash);
- E = invested capital per share;
- APC drawn from the ROIC series by the same rules as above;
- value = StockVal(E, APC) − net debt per share.

Financials (banks, insurers) switch only when equity is zero or negative. Missing equity does **not**
trigger the fallback: too few years with equity is a method-scope question (below). `screen` and
`evaluate` share this one trigger. In ROIC mode the ROIC series also replaces NROE in `evaluate`'s
profitability, persistence and stability scores and in the value test; `valuation.returnsMetric` says
which series was used.

## Method scope (plugin rule): out-of-method companies

StockVal values a company from its own reported record, so valuekit first checks that the record exists.
A company is **out-of-method** when either of these holds:

- **Track record:** fewer than 3 of the last 5 fiscal years report both net income and equity. A loss
  or negative equity counts as reported; missing data is what fails. Losses are for the value gates.
- **Seasoning:** those years come from fewer than 3 of the company's own 10-K filings. A first 10-K
  carries two or three comparative years, but it is one filing. Each year's `accn` (written by
  `valuekit edgar`) is the accession of the first 10-K that reported it, and the rule counts distinct
  accessions. When `accn` is missing (older or hand-filled files) the rule is not applied and valuekit
  warns "seasoning not checked".

Fiscal years added to a manual file by amendments never count toward the 3-year track record (filling a
missing value in an existing year does).

`screen` lists such rows with status `out-of-method` and the reasons; they are counted in
`counts.outOfMethod` and never ranked. `evaluate` refuses (exit 2) with `"scope": "out-of-method"`, a
`reason` starting `out-of-method:` and the individual `reasons`.

**Routing.** An out-of-method company is outside StockVal's scope: do not rate or value it, by valuekit
or by hand, and do not offer a "rough StockVal". Only out-of-method companies may be routed to a
different kind of analysis: the `investment-thesis` skill (`thesis-method.md`), which writes a
SPECULATIVE thesis with no rating, no value and an expiry date. `valuekit facts <TICKER>` reports the
same scope check (`methodScope`) together with what the company has filed, without valuing anything.
A company that was judged by the method and failed (screen status `rejected`, or an evaluate SELL or
HOLD) has its answer: report it, and never re-route it elsewhere as a consolation.

## Where StockVal breaks (say so in reports)

- **Tiny or negative equity** from heavy buybacks, large write-offs or intangible-heavy models
  (software, brands). ROE can run to 100%+ and StockVal then overstates value. `valuekit` flags
  NROE above 60% and switches to an ROIC-based fallback when equity is negative or equity/assets is 10%
  or less. In those cases, rely more on the owner-earnings DCF and multiples cross-checks.
- **Financials.** Banks and insurers run on thin equity by design. NROE is still meaningful, but
  Altman Z, gross margin and debt/FCF are not.
- **Cyclicals.** The 5-year median can sit at a peak or a trough. Use 10 years and the bear case.
- **Franking.** The franking gross-up applies only to Australian companies.
