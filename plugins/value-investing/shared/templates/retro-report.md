# Retrospective: <TICKER or "portfolio"> (<yyyy-MM-dd>)

Trigger: <confirmed SELL / TRIM / rebalance | thesis expiry | reviewBy | on request>
Predictions reviewed: <prediction ids and their dates>
Data as of: <date>. Sources: <Alpaca bars/snapshot dates, filings with accession numbers, `valuekit retro` output file>

Educational research, not financial advice.

## 1. What we predicted and what happened

| Item | At the call | Now | Change |
|---|---|---|---|
| Price | | | |
| Total return | | | |
| Benchmark (SPY) | | | |
| Excess return vs benchmark | | | |
| Fundamentals (NROE, margins, share count) | | | |

## 2. Claims

| Claim | Metric / op / target / by / test (touch or at) | Verdict (SUPPORTED, REJECTED, PENDING, INCONCLUSIVE; JUDGE resolved by the agent) | Evidence (value and date from `valuekit retro`, or cited source) |
|---|---|---|---|

`touch`: met at any close by the deadline. `at`: the value at the last close on or before the deadline,
decided only once it has passed. Fundamentals claims use the latest fiscal year ending by the deadline
(fiscal-year end, not filing date). For a JUDGE claim, record the verdict you reached and the source.

## 3. Attribution

- Value gap closed:
- Fundamentals changed:
- Market or sector move:
- News or one-off:
- Luck or process? Decision quality (judged on what was known then): <good / mixed / poor>. Outcome quality: <good / mixed / poor>.

## 4. What worked and what did not

- Process:
- Data and assumptions (including amendments used):
- Gates and thresholds:
- Sizing and timing:

## 5. Learnings

| Id | Statement (a candidate rule change) | Status (hypothesis / adopted / retired) | Evidence (retro ids, count) |
|---|---|---|---|

## Bias check

- Hindsight (judged by what was known then?):
- Survivorship (names we passed on included?):
- Sample size:
- Recency:

Safety rules (paper-only orders, explicit confirmation, method scope) are not changed by any learning.
