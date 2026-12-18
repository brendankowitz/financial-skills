# value-investing

Three agent skills built around **Brian McNiven's StockVal** valuation method, plus mainstream
forensic-accounting and portfolio-theory evidence. They are designed to work with **internet
research** (SEC EDGAR, filings, company sites) and the **Alpaca paper-trading MCP server** (prices,
bars, news, corporate actions, positions, watchlists, paper orders).

| Skill | What it does |
|---|---|
| `value-candidate-screener` | Universe → shortlist / watchlist / rejects. Gates: normalised ROE > required return over 5 years (McNiven), persistence, Altman Z distress, Piotroski F ≤ 3, net debt/FCF ≥ 3, and price at least 15% below StockVal value. Beneish M is a warning only. Can save an Alpaca watchlist |
| `company-value-evaluator` | One company → report with a 0–100 score, bear/base/bull StockVal values, upside and downside, implied return, RR sensitivity, confidence grade and BUY/HOLD/SELL. The required margin of safety widens as confidence falls |
| `portfolio-diversification-audit` | Alpaca positions → diversification scorecard (holdings count, HHI and effective N, sector and industry caps, Ledoit-Wolf-shrunk covariance, sample pairwise correlation, risk contributions), value overlay, and band-based, wash-sale-aware rebalancing proposals. Paper orders are placed only on explicit confirmation |

The skills chain: **screen → evaluate → audit**.

## Requirements

- **.NET 10 SDK** for `shared/scripts/valuekit.cs`, a single-file app run with `dotnet run valuekit.cs -- <command>`.
  All arithmetic (StockVal, F/Z/M scores, scoring, covariance, trade proposals) happens in this
  deterministic script, which emits JSON, so the model reports numbers rather than computing them.
- **Alpaca MCP server** connected to a **paper** account.
- **Web access** for SEC EDGAR (`data.sec.gov`, `www.sec.gov`) and for research. SEC requires a
  User-Agent with contact details: pass `--user-agent "Name email"` or set `SEC_USER_AGENT`.
- Optional: `APCA_API_KEY_ID` / `APCA_API_SECRET_KEY` let `valuekit bars` fetch large bar sets
  directly instead of passing them through the model's context.

## valuekit commands

```text
valuekit edgar <TICKER[,TICKER...]> [--years 10] [--user-agent "Name email"] [--out-dir dir]
valuekit stockval --equity E --apc A --rr R --payout P [--price P] [--gross-up 1.0]
valuekit evaluate <fundamentals.json> --price P [--rr 0.10] [--context ctx.json] [--asof yyyy-MM-dd]
valuekit screen <fundamentals.json|dir...> --prices prices.json [--rr 0.10] [--band 0.15] [--rr-overrides f.json]
valuekit portfolio <portfolio.json> --bars bars.json [--bars more.json ...]
valuekit bars <SYM[,SYM...]> --out bars.json [--years 3] [--timeframe 1Week] [--feed iex]
```

Input formats are in `shared/templates/*.example.json`. Exit code 2 means a refusal, for example
fewer than 3 years of data or fundamentals more than 15 months old.

## Attribution: what is McNiven's

- **McNiven:**
  - the StockVal formula V = E × [((APC/RR) × RI) + D] / RR;
  - normalised ROE;
  - the 5-year review period;
  - an RR of about 12–16% that rises with risk;
  - "worth more than book only if NROE > RR";
  - his philosophy on valuation versus speculation, dividend huggers and analyst calls.
- **Practitioner extensions** (Strawman/Clime): the ±15% bands, the implied return, and the
  RR = deposit rate + premium construction.
- **This plugin's fallbacks** (labelled in the references and report templates): the forensic gates, persistence and
  leverage rules, the default RR of 10%, score weights, scenario rules (including the
  falling-NROE midpoint haircut and the ROIC fallback), confidence model, and the rating bands (after
  Morningstar's uncertainty logic). It also supplies the diversification and rebalancing defaults
  (DeMiguel et al., Campbell et al., Bessembinder, Daryanani, Vanguard).

McNiven's own diversification, "wonderful business" thresholds and sell rules are not publicly
verifiable and are **not** attributed to him. See `shared/references/stockval.md`.

## Disclaimer

Educational tools, not financial, investment or tax advice. Model values depend on the APC and RR
assumptions and are highly sensitive to RR. Confidence grades describe input quality, not the
probability of being right. Trades are proposals for a paper account.
