# financial-skills

A plugin marketplace of financial-analysis skills for **GitHub Copilot CLI**, **Claude Code** and
**Kimi Code**. It follows the layout of
[agent-marketplace](https://github.com/brendankowitz/agent-marketplace): one canonical content set,
with thin per-platform manifests.

## Plugins

| Plugin | Contents | License |
|---|---|---|
| `value-investing` | Brian McNiven's **StockVal** method turned into an entry skill (`value-investing`: setup and routing, which works even when loaded as a single SKILL.md) and three workflow skills: `value-candidate-screener`, `company-value-evaluator` (score, upside/downside, confidence, BUY/HOLD/SELL) and `portfolio-diversification-audit` (MPT diversification scorecard plus band-based, wash-sale-aware rebalancing). Uses SEC EDGAR and web research for fundamentals, and the **Alpaca paper-trading MCP** for prices, news, positions, watchlists and (on explicit confirmation) paper orders. Calculations live in a .NET 10 file-based app (`valuekit.cs`), which is also published as self-contained binaries, so no SDK is needed. See [plugins/value-investing/README.md](plugins/value-investing/README.md). | MIT |

Skills auto-apply by description and can be invoked with a slash command (`/value-investing`, `/value-candidate-screener`,
`/company-value-evaluator`, `/portfolio-diversification-audit`).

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

### Claude Duet, Copilot SDK agents (grokbot) and sandboxes

Load `plugins/value-investing/skills/value-investing/SKILL.md` on its own; it bootstraps the rest. For
the Copilot SDK, point `SkillDirectories` at `plugins/value-investing/skills`. Network hosts, Alpaca tool
name mapping and maintainer steps (releases, the nightly `data` branch) are in
[docs/agent-compatibility.md](docs/agent-compatibility.md).

### Prerequisites

- valuekit: the prebuilt binary that the skills download from GitHub Releases, **or** the
  [.NET 10 SDK](https://dot.net).
- An Alpaca MCP server connected to a **paper** account.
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
.github/workflows/release-valuekit.yml   Tag valuekit-v* -> self-contained valuekit binaries + SHA256SUMS in a Release
.github/workflows/refresh-fundamentals.yml  Nightly SEC EDGAR fetch for data/tickers.txt -> `data` branch
data/tickers.txt                       Tickers kept fresh on the `data` branch
docs/agent-compatibility.md            Claude Duet, Copilot SDK (grokbot) and sandbox notes
```

When you add a plugin, list it in all three marketplace files and in `kimi.plugin.json`.

## Disclaimer

Educational tools, not financial, investment or tax advice.
