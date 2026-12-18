# News and filings taxonomy

McNiven set no rule for news. In these skills, news affects only (a) the APC and RR assumptions and
(b) risk flags. It never produces a BUY on its own. Classify each item from the last 90 days of
Alpaca `get_news` and the last 12 months of filings as one of the following.

| Class | Examples | Effect |
|---|---|---|
| **Positive catalyst** | Results ahead of guidance with a guidance raise; clustered open-market insider buying (2+ officers, Form 4 code P); buybacks while the price is **below** StockVal value; credible new segment growth | +10 to +30 each to the news score. A guidance raise may support a bull APC |
| **Thesis risk** | Guidance cut; margin compression; lost major customer; heavy insider selling (not 10b5-1 routine); buybacks **above** value; dilutive acquisition; rising leverage | −10 to −30 each. A sustained ROE threat lowers the base APC toward the bear case |
| **Red flag** | CEO or CFO departure without succession; auditor change or resignation; restatement or non-reliance (8-K item 4.02); SEC or DoJ investigation; material weakness; going-concern language; major litigation or regulatory action; delayed filing (NT 10-K/10-Q) | Add to `news.redFlags[]`. **Raise RR by 2–4 points** or require manual review. In `valuekit evaluate`, any red flag caps the score at 49 and forces SELL until `overridesReviewed: true` |
| **Data adjustment** | Split, reverse split, spin-off, special dividend, merger (Alpaca `get_corporate_actions`) | Check that per-share figures and price history are adjusted. Not scored |
| **Noise** | Price-move recaps, "stocks to watch" lists, analyst target changes without a valuation | Ignore. McNiven calls valuation-free calls "an unjustified expression of opinion" |

## Producing `news` for context.json

```json
"news": {
  "score": 15,
  "uncertainty": "medium",
  "redFlags": [],
  "catalysts": ["FY guidance raised 2026-10-28 (8-K)"],
  "risks": ["Gross margin down 180 bp y/y"],
  "items": [{"date": "2026-10-28", "class": "positive", "headline": "...", "source": "Benzinga via Alpaca"}]
}
```

- `score` is the net of the classified items, clamped to −100…+100. 0 means neutral or no news.
- `uncertainty` describes how wide the plausible outcomes are:
  - `low`: a stable, well-covered business with no pending binary events.
  - `medium`: the default.
  - `high`: pending litigation or regulatory decisions, a guidance gap, a new CEO, or a cyclical
    turning point.
  - `extreme`: distress, an investigation, or binary events such as FDA decisions or major contract
    awards.
- Keep 5–10 representative items with dates and sources. The report quotes them.
