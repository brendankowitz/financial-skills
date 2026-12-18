# financial-skills

A plugin marketplace of financial-analysis skills for **GitHub Copilot CLI**, **Claude Code** and
**Kimi Code**. It follows the layout of
[agent-marketplace](https://github.com/brendankowitz/agent-marketplace): one canonical content set,
with thin per-platform manifests.

## Plugins

| Plugin | Contents | License |
|---|---|---|
| `value-investing` | Brian McNiven's **StockVal** method turned into three skills: `value-candidate-screener`, `company-value-evaluator` (score, upside/downside, confidence, BUY/HOLD/SELL) and `portfolio-diversification-audit` (MPT diversification scorecard plus band-based, wash-sale-aware rebalancing). Uses SEC EDGAR and web research for fundamentals, and the **Alpaca paper-trading MCP** for prices, news, positions, watchlists and (on explicit confirmation) paper orders. Calculations live in a .NET 10 file-based app (`valuekit.cs`). See [plugins/value-investing/README.md](plugins/value-investing/README.md). | MIT |

Skills auto-apply by description and can be invoked with a slash command (`/value-candidate-screener`,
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

### Prerequisites

- [.NET 10 SDK](https://dot.net) (`dotnet --version` should report 10.x).
- An Alpaca MCP server connected to a **paper** account.
- Web access to `data.sec.gov` and `www.sec.gov`. The SEC requires a User-Agent with contact details,
  which the skills ask for.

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
```

When you add a plugin, list it in all three marketplace files and in `kimi.plugin.json`.

## Disclaimer

Educational tools, not financial, investment or tax advice.
