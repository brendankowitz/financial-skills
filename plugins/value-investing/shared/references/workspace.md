# The workspace: where research, ledger and learnings live

The skills produce things worth keeping: fetched fundamentals, hand-researched amendments, dated
research notes, evaluations, reports, a decision ledger and what you learned from past calls. Keep them
in one folder, `value-journal/`, in the most durable place the agent can write to. Do this once per
session, before any other work (entry skill, Step 0).

Anything this file says is UNVERIFIED is a claim the maintainers could not confirm in the agent's
documentation. Treat it as a guess: test it, and fall back to session-only if it fails.

## 1. Find or create it

1. Look for an existing `value-journal/workspace.json` in the candidate locations for your agent
   (section 2), in order. Use the first one found. Read it.
2. If none exists, pick the first writable location in the fallback order, tell the user where, and
   write `workspace.json`:

```json
{"root": "./value-journal", "kind": "repo", "createdAt": "2026-12-18", "agent": "claude-code"}
```

`kind` is one of `repo` (committed to git), `local` (a local folder), `onedrive`, `gdrive`, or
`session-only` (lost when the session ends).

3. Ask before creating anything outside the project folder, and before committing. For a repo-based
   agent, committing `value-journal/` is the user's choice: it is useful for continuity but is
   personal research. Offer both (commit it, or add `value-journal/` to `.gitignore`).

## 2. Durable storage per agent (fallback order)

| Agent | Locations, in order | Notes |
|---|---|---|
| Claude Code (local) | `./value-journal/` in the project, then `~/value-journal` | Local disk persists |
| Claude Code on the web, Copilot coding agent | `value-journal/` committed to the working branch / PR branch | The container is ephemeral. Work survives only if committed and pushed. Never push to the default branch without being asked |
| Claude.ai, Claude Desktop chat, Claude Duet | 1. A write-capable connector the user has enabled: **Google Drive** (can create files, and can change only files it created) or **Microsoft 365** OneDrive/SharePoint (writes are off by default and need an admin to enable them; Team/Enterprise only). 2. Otherwise **session-only**: files persist in the conversation sandbox only. Persistence across conversations is UNVERIFIED | At the end, list every file to download (section 8). Project knowledge files are not agent-writable (UNVERIFIED) |
| Claude API (code execution) | The store the developer passes in; else `$OUTPUT_DIR`, which is returned through the Files API | A container is reusable for up to 30 days if its ID is passed back; long-term storage is the developer's job. Copy results to `$OUTPUT_DIR` or they never reach the developer |
| Copilot CLI, Copilot SDK | `./value-journal/` in the project, then `~/value-journal` | Local disk persists |
| Grok Build | `./value-journal/` in the project, then `~/.grok/value-journal` | The project dir and `~/.grok/` stay writable |
| grok.com | OneDrive, only on Grok Business/Enterprise after admin consent (the connector's `Files.ReadWrite` can upload generated files). Otherwise **session-only** | Google Drive on grok.com is real-time access only and retains nothing. A persistent Grok filesystem is not documented (UNVERIFIED): instructions persist across conversations, data does not. Code execution is UNVERIFIED, so expect manual mode |
| Kimi Code | `./value-journal/` in the project, then `~/value-journal` | Local disk. Web search availability is UNVERIFIED |
| Anything else | Ask the user for a folder; else session-only | |

A connector that cannot create a folder tree is still usable: store the same files flat under one folder,
with the relative path in the file name (`research__KO__2026-12-18-moat.md`), and keep `INDEX.md`
pointing at them.

## 3. Layout

```
value-journal/
  workspace.json
  INDEX.md              read at session start: open theses, watchlist, last decisions, review-by dates
  ledger.jsonl          append-only decisions
  learnings.md          current learnings list (hypothesis / adopted / retired), with dated history below
  predictions/<T>-<yyyy-mm-dd>-<id>.json   one testable prediction per decision (section 7)
  retros/<yyyy-mm-dd>-<T or portfolio>.md  retrospectives / postmortems (section 7)
  research/<T>/<yyyy-mm-dd>-<topic>.md   cited, dated notes; red flags; unusual items with sources
  market/<yyyy-mm-dd>-prices.json        price snapshots (Alpaca responses, saved unchanged)
  fundamentals/         fetched <T>.fundamentals.json (never hand-edited) and <T>.amendments.json
                        (years an amendment adds to a manual file never count toward the method-scope track record)
  reports/              screen, evaluation and audit reports and their valuekit JSON
  theses/<T>-<yyyy-mm-dd>.md             investment-thesis reports (SPECULATIVE): signposts, kill criteria, expiry;
                                         beside each its .implied.json and optional .context.json (the valuekit
                                         facts evidence is research/<T>/<yyyy-mm-dd>-facts.json)
```

valuekit works on paths it is given. Point it at the workspace: `VK fetch ... --out-dir
<root>/fundamentals`, prices to `<root>/market/<date>-prices.json`, reports to `<root>/reports/`. The
launcher and setup log stay in `./value-work/.kit/`, which is scratch and never committed. valuekit's
default `--out-dir` (`value-work/fundamentals`) is scratch too: always pass `--out-dir <root>/fundamentals`
to `fetch` and `edgar`, or the files do not land in the workspace.

## 4. Session start and end

At the start, after finding the workspace:

1. Read `INDEX.md`, the last 20 lines of `ledger.jsonl`, and `learnings.md`. Note the **adopted**
   learnings. When an adopted learning changes a decision or an input this session, say so explicitly.
2. For the tickers in play, read any `fundamentals/<T>.amendments.json` and the newest
   `research/<T>/` notes.
3. Say what is stale: fundamentals with `fetchedAt` more than 10 days old, a latest fiscal year more than
   15 months old, prices that are not from this trading day, news older than 90 days, open theses past
   their review-by date.
4. Once valuekit (`VK`) and the Alpaca connector are set up (entry skill, Step 1e), save Alpaca
   `get_stock_bars` for the predictions' tickers and SPY under `market/` and run
   `VK retro <root>/predictions --bars <bars.json> --fundamentals <root>/fundamentals`. For every
   prediction with `reviewStatus` `due` or `overdue`, the retrospective is **mandatory** (section 7):
   write it this session unless the user declines, and log the decline in the ledger as a `note`.
   Without valuekit, find those predictions by reading their `reviewBy` dates.
   One malformed prediction file stops the whole run (exit 1, the message names the file). Fix it if
   the fix is clear, otherwise move it to `predictions/invalid/` (not read by the directory run), append a
   ledger `note` naming the file and the reason, and run `VK retro` again (skip it when no `*.json` is
   left directly in `predictions/`: an empty directory is also exit 1).

At the end: update `INDEX.md`, append to `ledger.jsonl` and `learnings.md` as needed, then follow
section 8 for getting results out.

**Definitions used by every skill.** *Fresh* price: an Alpaca snapshot taken in the current session,
on the current trading day. *Recent* news: the last 90 days. *Fresh* fundamentals: `fetchedAt` within 10
days and the latest fiscal year ended within 15 months.

## 5. File formats

**`INDEX.md`**: one line per artifact or open item, newest first:

```
2026-12-18 | KO | evaluate | reports/KO-evaluation.md | HOLD, score 61, review by 2027-03-18
```

**`ledger.jsonl`**: append-only, one JSON object per line. Never rewrite or delete a line; correct a
mistake with a new `note` entry.

```json
{"ts": "2026-12-18T14:03:00Z", "kind": "evaluate", "tickers": ["KO"], "summary": "HOLD, score 61, RR 10%", "files": ["reports/KO-evaluation.json"], "rationale": "NROE persistent but price within 6% of base value"}
```

`kind` is `screen`, `evaluate`, `audit`, `thesis`, `prediction`, `retro`, `trade-proposed`, `trade-confirmed` or `note`. For
`trade-confirmed` include the order ids and the account number prefix `PA...` only.

**`learnings.md`**: see section 7 (the list is kept current; history entries are dated and never deleted).

**Research notes** (`research/<T>/<date>-<topic>.md`): the claim, the source URL, the retrieval date,
and whether the source is primary (SEC filing, company IR) or a lead (aggregator). Red flags and
unusual items found while screening go here, with the ledger `screen` entry pointing to them, and so does
every finding behind an investment thesis (one note per research dimension or document). A figure that
`valuekit evaluate` should use goes in `fundamentals/<T>.amendments.json` with its source and date; the
note is the evidence, the amendment is the input.

## 6. Never store

API keys or Alpaca keys; the SEC contact (it lives in `~/.config/valuekit` or `SEC_USER_AGENT`, never in
a synced or committed store); account numbers beyond the `PA...` paper prefix; verbatim copies of
paywalled articles.

## 7. Predictions, retrospectives and learnings

The agent learns from its own calls. Every decision, and every investment thesis, records a testable
prediction. Every confirmed SELL, trim or rebalance (speculation-sleeve trims and exits included), every
thesis expiry or kill criterion met, and every prediction past its `reviewBy` gets a retrospective
(postmortem); its learnings feed later decisions. A thesis's record (`kind` `thesis`, `action` `WATCH`,
`reviewBy` = its expiry, claims from its kill criteria and signposts) is described in `thesis-method.md`,
"The prediction record and the retrospective".

**Prediction record**, written at decision time to `predictions/<T>-<yyyy-mm-dd>-<id>.json` (template:
`shared/templates/prediction.example.json`) and logged to the ledger as kind `prediction`:

| Field | Meaning |
|---|---|
| `id`, `ticker`, `madeAt` | e.g. `KO-2026-12-18-a1` |
| `kind` | `evaluate`, `screen`, `thesis` or `audit` |
| `action` | `BUY`, `HOLD`, `SELL`, `TRIM`, `WATCH` or `NO-ACTION`. Screen `rejected` and `watchlist` names get records too (`NO-ACTION`, `WATCH`) so passed-on names can be checked |
| `priceAtCall`, `benchmark`, `benchmarkAtCall` | The price and the benchmark level (SPY) at the call |
| `horizonDays`, `reviewBy` | When to review. Always record `reviewBy`: valuekit accepts a prediction without it, but a mechanical claim with no `by` and no `reviewBy` can never be REJECTED (an at-deadline claim stays PENDING for ever) |
| `claims[]` | Each testable: `id`, `text`, `metric`, `op` (`ge`, `gt`, `le`, `lt`, `eq`), `target`, `by` (defaults to `reviewBy`), optional `test` (`touch` or `at`, price metrics only). Word the text to match the test: "reaches 72 at some close by reviewBy" (touch), "beats SPY at reviewBy" (at) |
| `inputs` | StockVal, APC, RR, rating, score, confidence, amendments used, files |
| `rationale`, `risks`, `killCriteria` | Short why, what could go wrong, what would end the thesis |

`valuekit retro` checks claims mechanically: `price`, `totalReturn` (vs `priceAtCall`), `excessReturn` (vs
the benchmark), and fundamentals fields or `nroe` from a newer fundamentals file. Anything else is a
text-only claim that the agent judges, citing evidence.

```
valuekit retro <prediction.json|dir...> --bars bars.json [--bars more.json ...] [--fundamentals dir] [--asof yyyy-MM-dd] [--rr 0.10] [--amendments file|dir | --no-amendments]
```

Arguments are prediction files or directories (every `*.json` directly inside, e.g. `<root>/predictions`;
subfolders such as `predictions/invalid/` are not read). Any malformed file is a usage error (exit 1)
that names the file and stops the run: fix it or move it to `predictions/invalid/`, log a ledger `note`,
and re-run (section 4).
Tickers and benchmarks are upper-cased on load. `--fundamentals` is the folder holding
`<T>.fundamentals.json` (amendments apply as in `evaluate`); a fundamentals claim without it is
INCONCLUSIVE. `--rr` is the target for an `nroe` claim with no `target`.

**How a claim is tested.** The window is `madeAt` to `min(by, asOf)`; `by` defaults to `reviewBy`.

- `touch` (default for `price` with `ge`/`gt`): met at any close in the window. SUPPORTED at the first
  such close; REJECTED once `by` has passed without one; PENDING before.
- `at` (the default otherwise: `totalReturn`, `excessReturn`, every `le`/`lt` claim, and `price` `eq`):
  the value at the last close on or before `by`. SUPPORTED or REJECTED only once `by` has passed; before
  that PENDING, with the latest close as evidence. A mid-horizon spike does not count. With no `by` and
  no `reviewBy` it stays PENDING.
- Stale bars: when the close that would decide a claim after `by` has passed (the `at` close, or the last
  close on or before `by` for a `touch` claim that was never met) is more than 7 calendar days before `by`,
  the claim is INCONCLUSIVE ("latest close <date> is more than 7 days before <by>: bars too old to
  decide"), with that close as evidence. Fetch bars that reach the deadline and re-run.
- Fundamentals claims (`nroe`, fundamentals fields) take the latest fiscal year ending after `madeAt` and
  on or before `by`, by **fiscal-year end, not filing date**: a FY ending before `by` but filed after it
  still counts once the newer file has it. Met → SUPPORTED; not met after `by` → REJECTED; otherwise
  PENDING. `test` does not apply (a usage error if given).

Verdicts: SUPPORTED, REJECTED, PENDING (not decided yet), INCONCLUSIVE (data missing; the note says
which) and JUDGE (a text claim: the agent judges it with cited evidence and records SUPPORTED, REJECTED
or INCONCLUSIVE in the retro).

| Output key | Meaning |
|---|---|
| `predictions[].reviewStatus` | `not-yet` (before `reviewBy`), `due` (0-30 days after it), `overdue` (later), `none` (no `reviewBy`) |
| `predictions[].totalReturn`, `excessReturn`, `maxDrawdown`, `bestClose`, `worstClose` | Price-only (no dividends), from `priceAtCall` to the last close on or before `asOf` |
| `predictions[].claims[].test` | `touch` or `at` as applied (null for fundamentals and text claims) |
| `predictions[].claims[].verdict` | One of the verdicts above |
| `predictions[].claims[].evidence` | `value` and `date` behind the verdict, and `note`: how it was decided or which data is missing |
| `predictions[].summary` | Verdict counts for that prediction |
| `totals.hitRate` | supported / (supported + rejected) over mechanical claims; null when both are 0 |
| `totals.byAction` | The same counts and hit rate per `action`; predictions without one count as `UNSPECIFIED` |
| `notes` | Data gaps, amendments applied, claims with no deadline |

Where the installed valuekit has no `retro` command, compute the same numbers from the bars by hand and
say so.

**Retrospective**, written to `retros/<yyyy-mm-dd>-<T or portfolio>.md` (template:
`shared/templates/retro-report.md`) and logged as kind `retro`. It is mandatory after every confirmed
SELL, TRIM or rebalance (speculation-sleeve trims included), at thesis expiry or when a thesis's kill
criterion is met, and at `reviewBy`; optional any time. Sections:

1. What we predicted (prediction ids) and what happened: prices, total return, excess return vs the
   benchmark, fundamentals change. Numbers from data, cited.
2. Per claim: SUPPORTED, REJECTED, PENDING, INCONCLUSIVE, or JUDGE resolved by the agent with cited
   evidence, with the `test` used and the evidence.
3. Attribution: value gap closed, fundamentals changed, market or sector move, news or one-off. Luck or
   process? Separate decision quality from outcome quality: good process with bad luck is not a mistake.
4. What worked and what did not: process, data, assumptions, gates, sizing, timing.
5. Learnings: each a candidate rule change with its evidence count.

**Biases to check in every retro:** hindsight (judge by what was known then), survivorship (include the
names we passed on), small samples, recency.

**`learnings.md` lifecycle.** The top of the file is the current list; each learning has an id, statement,
status, evidence (retro ids), first seen and last updated. Below it, dated history entries are appended
and never deleted.

- `hypothesis`: new, from one or two retros.
- `adopted`: supported by at least 3 independent retros (different tickers or periods). Adopted learnings
  are applied as explicit, visible adjustments (for example a higher RR for a sector) and the skill says
  when one changed a decision. They are never applied silently.
- `retired`: contradicting evidence demotes it. Keep it in the list with the reason.

`INDEX.md` shows adopted learnings and predictions due for review. **Learnings never loosen a safety rule**:
paper-only orders, explicit confirmation of the exact trade list, and the method-scope refusal stay as
written.

## 8. Getting results out

| Agent | How |
|---|---|
| Claude Code, Copilot CLI/SDK, Grok Build, Kimi | The files are on disk. Say where |
| Claude Code on the web, Copilot coding agent | Commit `value-journal/` to the branch and open or update the PR (only if the user asked) |
| Claude.ai, Desktop, Duet | If the store is session-only, end with a list of files to download (`INDEX.md`, `ledger.jsonl`, `learnings.md`, new `predictions/`, `retros/`, `research/`, `reports/`, `theses/`, any `*.amendments.json`) and offer to bundle them. Ask the user to upload them again next time, or enable a Drive/OneDrive connector |
| Claude API | Copy to `$OUTPUT_DIR`; the developer fetches them through the Files API |
| grok.com | Upload to OneDrive where enabled; otherwise paste the files into the chat and tell the user to save them |

A session-only store must be stated plainly at the start ("nothing I write will survive this chat") and
again at the end with the download list.
