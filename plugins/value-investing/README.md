# value-investing

Four agent skills built around **Brian McNiven's StockVal** valuation method, plus mainstream
forensic-accounting and portfolio-theory evidence. They are designed to work with **internet
research** (SEC EDGAR, filings, company sites) and the **Alpaca paper-trading MCP server** (prices,
bars, news, corporate actions, positions, watchlists, paper orders).

| Skill | What it does |
|---|---|
| `value-investing` | Entry skill. Sets everything up, even when this SKILL.md is loaded on its own: it finds the toolkit next to it or downloads it pinned to the release tag, runs `valuekit.py` with Python 3, and stores the user's SEC contact once if EDGAR is needed. It also sets up the `value-journal/` workspace and reads past learnings. It routes to the three skills below, screens a handful of tickers itself, and has a manual mode for agents without a shell. See [docs/agent-compatibility.md](../../docs/agent-compatibility.md) |
| `value-candidate-screener` | Universe → shortlist / watchlist / rejects. Gates: normalised ROE > required return over 5 years (McNiven), persistence, Altman Z distress, Piotroski F ≤ 3, net debt/FCF ≥ 3, and price at least 15% below StockVal value. Beneish M is a warning only. Can save an Alpaca watchlist |
| `company-value-evaluator` | One company → report with a 0–100 score, bear/base/bull StockVal values, upside and downside, implied return, RR sensitivity, confidence grade and BUY/HOLD/SELL. The required margin of safety widens as confidence falls |
| `portfolio-diversification-audit` | Alpaca positions → diversification scorecard (holdings count, HHI and effective N, sector and industry caps, Ledoit-Wolf-shrunk covariance, sample pairwise correlation, risk contributions), value overlay, and band-based, wash-sale-aware rebalancing proposals. Paper orders are placed only on explicit confirmation |

The skills chain: **screen → evaluate → audit**. Every decision records a testable prediction; every
confirmed SELL, trim or rebalance, and every prediction past its `reviewBy` (checked at session start),
gets a retrospective whose learnings (hypothesis, then adopted after at least 3 independent supporting
retros) feed later sessions. `valuekit retro` checks the mechanical claims (price, total and excess return,
fundamentals fields) against Alpaca bars and a newer fundamentals file: a price target is met if any close
reaches it (`touch`); returns and "stays below" claims are judged at the deadline (`at`); fundamentals use
the latest fiscal year ending by the deadline. The agent judges the rest (verdict JUDGE) with cited
evidence. Output keys and rules: `shared/references/workspace.md` section 7. Learnings never loosen a
safety rule.

## Requirements

- **valuekit**, the calculator: `python3 shared/scripts/valuekit.py <command>` (Python 3.9+, standard
  library only, so it runs in agent sandboxes with no install step). The equivalent .NET version is
  `dotnet run shared/scripts/valuekit.cs -- <command>`. The two are kept identical by the conformance
  suite in `tests/valuekit` (`python3 tests/valuekit/run_tests.py --impl both`). All arithmetic
  (StockVal, F/Z/M scores, scoring, covariance, trade proposals) happens in this deterministic
  script, which emits JSON, so the model reports numbers rather than computing them.
- **Alpaca MCP server** connected to a **paper** account. The skills decide paper or live from live
  evidence (account number, then URL, then connector name last); see
  `shared/references/alpaca-connector.md`.
- **Fundamentals:** `valuekit fetch` / `edgar` read SEC EDGAR (`data.sec.gov`, `www.sec.gov`), which needs
  a User-Agent with the **user's own** contact details. Supply it with `--user-agent "Name email"`, with
  `SEC_USER_AGENT`, or store it once with `valuekit config --sec-user-agent "Name email"`. This repo ships
  no data and no shared contact. Where sec.gov is unreachable, the agent reads SEC JSON, filings or IR
  pages with its own web tools and builds a `"source": "manual"` fundamentals file with per-figure
  provenance in `<T>.amendments.json`. `VALUEKIT_DATA_URL` optionally points `fetch` at a mirror you
  maintain yourself.
- **Amendments:** never hand-edit a fetched file. Researched values (unusual items, gap fills) go in
  `<T>.amendments.json` beside it, each with a `source` and `date`; `evaluate` and `screen` apply it
  automatically (`--amendments`, `--no-amendments`) and flag "N amended values (not SEC data)". Units: any,
  consistent within a file (EDGAR is raw USD).
- **Workspace:** the skills keep research, reports, a decision ledger, predictions, retrospectives and
  learnings in a `value-journal/` folder placed in the most durable store the agent can write to
  (`shared/references/workspace.md`). Add `value-journal/` to `.gitignore` or commit it, as you prefer.
- **Web access** for research (filings, news, company sites).
- Optional: `APCA_API_KEY_ID` / `APCA_API_SECRET_KEY` let `valuekit bars` fetch large bar sets
  directly instead of passing them through the model's context.

## valuekit commands

```text
valuekit fetch <TICKER[,TICKER...]> [--tickers-file f] [--source auto|data|edgar] [--max-age-days 10] [--years 10] [--user-agent "Name email"] [--out-dir DIR] [--replace-manual]
valuekit edgar <TICKER[,TICKER...]> [--tickers-file f] [--years 10] [--user-agent "Name email"] [--out-dir dir] [--replace-manual]
valuekit stockval --equity E --apc A --rr R --payout P [--price P] [--gross-up 1.0]
valuekit evaluate <fundamentals.json> --price P [--rr 0.10] [--context ctx.json] [--asof yyyy-MM-dd] [--amendments file|dir] [--no-amendments]
valuekit screen <fundamentals.json|dir...> --prices prices.json [--rr 0.10] [--band 0.15] [--rr-overrides f.json] [--asof yyyy-MM-dd] [--amendments file|dir] [--no-amendments]
valuekit retro <prediction.json|dir...> --bars bars.json [--bars more.json ...] [--fundamentals dir] [--asof yyyy-MM-dd] [--rr 0.10] [--amendments file|dir | --no-amendments]
valuekit portfolio <portfolio.json> --bars bars.json [--bars more.json ...]
valuekit bars <SYM[,SYM...]> --out bars.json [--years 3] [--timeframe 1Week] [--feed iex]
valuekit config [--sec-user-agent "Name email"] [--local] [--clear]
valuekit version
```

Input formats are in `shared/templates/*.example.json`. Exit codes: 0 ok, 1 usage error, 2 refused (for example
an out-of-method company or fundamentals more than 15 months old), 3 error (also `fetch` when no
ticker succeeded, and `bars` when Alpaca returns a non-2xx response).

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

**Method scope.** StockVal needs a record to value: a company with fewer than 3 of the last 5 fiscal
years reporting both net income and equity, or fewer than 3 of its own 10-K filings behind them (an
IPO's first 10-K is one filing however many comparative years it carries), is **out-of-method**.
`screen` lists it as `out-of-method` and `evaluate` refuses it; it is never rated or valued here. Only
out-of-method companies may be routed elsewhere (a future investment-thesis skill; for now, say they are
outside StockVal's scope). A company that failed a value gate has its answer and is never re-routed as a
consolation. Details: `shared/references/stockval.md`.

McNiven's own diversification, "wonderful business" thresholds and sell rules are not publicly
verifiable and are **not** attributed to him. See `shared/references/stockval.md`.

## Disclaimer

Educational tools, not financial, investment or tax advice. Model values depend on the APC and RR
assumptions and are highly sensitive to RR. Confidence grades describe input quality, not the
probability of being right. Trades are proposals for a paper account.
