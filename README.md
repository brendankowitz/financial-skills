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

### Claude Duet, Claude.ai, Copilot SDK agents, Grok and other sandboxes

- **Claude.ai and Claude Duet** (which inherits the account's skills): upload `value-investing.zip` as a
  custom skill. It is a self-contained bundle: get it from a release, or build it with
  `python3 tools/package_skills.py`.
- **Copilot SDK:** point `SkillDirectories` at `plugins/value-investing/skills`.
- **Grok Build:** copy the skills into `~/.grok/skills/`.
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
- Fundamentals come from this repo's nightly `data` branch (`raw.githubusercontent.com`), with SEC
  EDGAR (`data.sec.gov`, `www.sec.gov`) as the fallback. EDGAR needs a contact (name and email). The
  skills ask for it once and store it with `valuekit config`.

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
.github/workflows/package-skills.yml     Builds the self-contained skill bundle (dist/value-investing.zip); attaches it to v* releases
tests/valuekit/                         Cases, fixtures (incl. trimmed SEC responses) and golden outputs; run_tests.py
tools/package_skills.py                 Builds the skill bundle
.github/workflows/refresh-fundamentals.yml  Nightly SEC EDGAR fetch for data/tickers.txt -> `data` branch
data/tickers.txt                       Tickers kept fresh on the `data` branch
docs/agent-compatibility.md            Claude Duet, Claude API, Copilot SDK and Grok research, decisions and setup
```

When you add a plugin, list it in all three marketplace files and in `kimi.plugin.json`.

## Disclaimer

Educational tools, not financial, investment or tax advice.
