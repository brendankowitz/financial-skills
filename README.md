# financial-skills

A plugin marketplace of financial-analysis skills for **GitHub Copilot CLI**, **Claude Code** and
**Kimi Code**. It follows the layout of
[agent-marketplace](https://github.com/brendankowitz/agent-marketplace): one canonical content set,
with thin per-platform manifests.

## Plugins

| Plugin | Contents | License |
|---|---|---|
| `value-investing` | Brian McNiven's **StockVal** method turned into an entry skill (`value-investing`: setup and routing, which works even when loaded as a single SKILL.md) and four workflow skills: `value-candidate-screener`, `company-value-evaluator` (score, upside/downside, confidence, BUY/HOLD/SELL), `portfolio-diversification-audit` (MPT diversification scorecard, band-based, wash-sale-aware rebalancing and a capped speculation sleeve) and `investment-thesis` (a SPECULATIVE, sourced, expiring thesis with no rating or value, only for companies the method cannot value, such as recent IPOs). Uses SEC EDGAR and web research for fundamentals, and the **Alpaca paper-trading MCP** for prices, news, positions, watchlists and (on explicit confirmation) paper orders. Calculations live in `valuekit.py`, a Python 3 standard-library script that runs in agent sandboxes with no install step. An equivalent .NET 10 file-based app, `valuekit.cs`, is kept identical by a shared test suite. See [plugins/value-investing/README.md](plugins/value-investing/README.md). | MIT |

Skills auto-apply by description and can be invoked with a slash command (`/value-investing`, `/value-candidate-screener`,
`/company-value-evaluator`, `/portfolio-diversification-audit`, `/investment-thesis`).

## Install

### GitHub Copilot CLI

```bash
copilot plugin marketplace add brendankowitz/financial-skills
copilot plugin install value-investing@financial-skills
```

### Claude Code

```bash
claude plugin marketplace add brendankowitz/financial-skills
claude plugin install value-investing@financial-skills
```

### Kimi Code

```
/plugins install https://github.com/brendankowitz/financial-skills
```

Then run `/reload`.

### Claude Duet, Claude.ai, Claude API, Copilot SDK agents, Grok and other sandboxes

Which agents need the zip and which install from git:

| Agent | Install | Zip needed? |
|---|---|---|
| Claude Code, Copilot CLI, Kimi Code | Marketplace or plugin install from git (above) | No |
| Copilot coding agent | Skills in the repo (`.github/skills`) or `gh skill install` | No |
| Copilot SDK | Point `skillDirectories` / `SkillDirectories` at a clone's `plugins/value-investing/skills` | No (needs a clone) |
| Grok Build | Copy the skills into `.grok/skills` or `~/.grok/skills`, or add the marketplace | No |
| Claude.ai, Claude Desktop chat, Claude Duet | Upload the zip (Plugins > Add > Upload plugin; older UI: Customize > Skills) | **Yes** |
| Claude API | Upload the zip (or the same layout as files) to the Skills endpoint | **Yes** |
| grok.com | Upload a file; whether skills can run code there is unverified | Probably |

**Where to get the zip.** `value-investing.zip` is attached to each tagged GitHub release (a `v*` tag).
Or build it locally: `python3 tools/package_skills.py` writes `dist/value-investing.zip`. CI builds and
smoke-tests it on every pull request, but it is not published from `main`. Kimi Code installs the latest
release of the repository by default (falling back to the default branch), so tag releases to keep it current.
- **Anything else:** the entry `SKILL.md` alone bootstraps the rest when the shell can reach GitHub.

Research notes, Alpaca tool-name mapping, network hosts and maintainer steps are in
[docs/agent-compatibility.md](docs/agent-compatibility.md).

### Prerequisites

- Python 3.9+ for `valuekit.py` (standard library only; nothing to install). The
  [.NET 10 SDK](https://dot.net) can run the equivalent `valuekit.cs` instead.
- An **Alpaca connector already set up in the agent**, pointing at a **paper** account (for example
  `https://paper-api.alpaca.markets/mcp`, or the local server with paper keys). The skills find and check
  it but never install it; without it they still screen and evaluate, with prices from you or cited web
  research. Per-agent notes are in [docs/agent-compatibility.md](docs/agent-compatibility.md).
- Fundamentals come from SEC EDGAR (`data.sec.gov`, `www.sec.gov`) through `valuekit`, with the user's
  own contact (name and email, stored with `valuekit config`; this repo has none), or from the agent's
  own web tools reading SEC JSON, filings or IR pages into a `"source": "manual"` file with provenance in
  `<T>.amendments.json`. Prices, bars and news come from the agent's Alpaca connector.
- Research, fetched data, amendments, reports, a decision ledger, predictions, retrospectives and
  learnings are kept in a `value-journal/` workspace in the most durable store the agent can write to
  (`plugins/value-investing/shared/references/workspace.md`). Repo-based agents may commit it or add
  `value-journal/` to `.gitignore`; `value-work/.kit/` (launcher, setup log, any local SEC contact) is
  scratch and is git-ignored.

## Layout

```
.claude-plugin/marketplace.json        Claude Code marketplace
.github/plugin/marketplace.json        Copilot CLI marketplace
.kimi-plugin/marketplace.json          Kimi marketplace catalog
kimi.plugin.json                       Kimi whole-repo install (lists every plugin's skills: update it when adding plugins)
plugins/<plugin>/
  plugin.json                          Copilot CLI manifest
  .claude-plugin/plugin.json           Claude Code manifest
  .kimi-plugin/plugin.json             Kimi manifest
  skills/<skill>/SKILL.md              Skills (name + description frontmatter only, for portability)
  shared/{references,scripts,templates}  Material shared by the plugin's skills, linked by relative path
.github/workflows/test-valuekit.yml      Conformance suite: valuekit.cs (reference) and valuekit.py (3.9-3.13, Linux/Windows/macOS)
.github/workflows/package-skills.yml     Builds and smoke-tests the skill bundle (dist/value-investing.zip) on PRs; attaches it to v* releases
tests/valuekit/                         Cases, fixtures (incl. trimmed SEC responses) and golden outputs; run_tests.py
tools/package_skills.py                 Builds the skill bundle
docs/agent-compatibility.md            Claude Duet, Claude API, Copilot SDK and Grok research, decisions and setup
```

When you add a plugin, list it in all three marketplace files and in `kimi.plugin.json`.

## Disclaimer

Educational tools, not financial, investment or tax advice.
