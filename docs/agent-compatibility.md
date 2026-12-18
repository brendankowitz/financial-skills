# Running value-investing outside a full plugin install

The `value-investing` plugin was built for Claude Code, Copilot CLI and Kimi Code. In those agents it is
installed whole, alongside the .NET SDK and direct SEC access. This page covers agents that load a
**single SKILL.md** or run in a **sandbox**, such as Claude Duet and agents built on the GitHub Copilot
SDK (grokbot, for example).

## What makes it portable

| Problem | Fix |
|---|---|
| Skills refer to `shared/` by relative path, so a SKILL.md saved on its own breaks | The `value-investing` entry skill (`plugins/value-investing/skills/value-investing/SKILL.md`) bootstraps itself. If `../../shared/` is missing, it clones the repo into `./value-work/.kit/` (or downloads the codeload tarball) and runs from there. The other three skills point to that step |
| valuekit needs the .NET 10 SDK | `release-valuekit.yml` publishes self-contained single-file binaries: `linux-x64`, `linux-arm64`, `linux-musl-x64`, `osx-arm64`, `osx-x64` and `win-x64`. `get-valuekit.sh` / `.ps1` download the right one, check `SHA256SUMS` and write the launcher `./value-work/.kit/bin/vk`. `dotnet run valuekit.cs` remains the fallback |
| `data.sec.gov` / `www.sec.gov` may be blocked, or throttled for cloud IPs | `refresh-fundamentals.yml` runs `valuekit edgar` nightly for `data/tickers.txt` and commits the JSON to the `data` branch. `valuekit fetch` reads `raw.githubusercontent.com/.../data/fundamentals/<T>.fundamentals.json` first and SEC EDGAR second |
| The SEC contact had to be asked for in every session | The nightly job uses the `SEC_USER_AGENT` repository secret, so data-branch tickers need no contact at all. For EDGAR fallbacks, `valuekit config --sec-user-agent "Name email"` stores the contact once in `~/.config/valuekit/config.json` (or `./value-work/.kit/config.json` with `--local`) |
| No shell, or GitHub is blocked as well | The entry skill's **manual mode** gives the StockVal arithmetic and core gates, worked by hand from the data-branch JSON, labelled as unverified |

## Network hosts

Allow these hosts in a sandbox's network policy for the full path. Package registries are not needed.

| Host | Used for |
|---|---|
| `github.com`, `codeload.github.com` | Toolkit clone or tarball, release downloads |
| `release-assets.githubusercontent.com`, `objects.githubusercontent.com` | Release asset redirects. GitHub has used both hosts |
| `raw.githubusercontent.com` | The data branch, and the entry SKILL.md itself |
| `data.sec.gov`, `www.sec.gov` | Optional: EDGAR fallback for tickers not on the data branch |
| Your Alpaca MCP server | Prices, bars, news, assets, watchlists, paper orders |

## Claude Duet

Load `plugins/value-investing/skills/value-investing/SKILL.md` as the skill. Its raw URL is
`https://raw.githubusercontent.com/brendankowitz/financial-skills/main/plugins/value-investing/skills/value-investing/SKILL.md`.
Connect the Alpaca MCP server to a **paper** account. That is all the skill needs:

1. Step 1 of the skill sets up `./value-work/.kit/` (the toolkit, a prebuilt `vk`, and `env`).
2. Step 3 screens a handful of tickers: `get_asset` to validate, `vk fetch` for fundamentals,
   `get_stock_snapshot` for prices, and `vk screen`.
3. Larger jobs route to the screener, evaluator or audit skill files inside the downloaded toolkit.

This repository has no Duet-specific configuration. The skill only assumes a shell and a working folder.
If Duet's sandbox has no shell, the skill falls back to manual mode.

## grokbot and other GitHub Copilot SDK agents

These notes are based on the Copilot SDK documentation (`github/copilot-sdk`, docs/features/skills.md and
mcp.md). The grokbot repository was not available when this was written, so adapt the names to its
configuration.

**Skills.** Clone this repo next to the agent, or let the entry skill bootstrap it. Then point
`SkillDirectories` at the plugin's `skills` folder. The SDK searches it recursively and loads each
subfolder's `SKILL.md`; the `shared/` folder sits outside `skills/`, so it is not mistaken for a skill.

```csharp
using GitHub.Copilot;

var repo = "/opt/financial-skills"; // git clone --depth 1 https://github.com/brendankowitz/financial-skills
await using var client = new CopilotClient();
await using var session = await client.CreateSessionAsync(new SessionConfig
{
    SkillDirectories = new List<string> { Path.Combine(repo, "plugins/value-investing/skills") },
    McpServers = new Dictionary<string, McpServerConfig>
    {
        // Key "alpaca": tools surface as alpaca-get_stock_snapshot, alpaca-get_asset, ...
        ["alpaca"] = new McpStdioServerConfig
        {
            Command = "<command that starts your Alpaca MCP server>",
            Args = new List<string> { /* its arguments */ },
            // Pass Alpaca PAPER keys through the server's env, never in the prompt.
            Tools = new List<string> { "*" },
        },
    },
});
```

A remote Alpaca MCP server uses `type: "http"`, `url`, `headers` and `tools` instead of `command`.
Node uses `skillDirectories` and `mcpServers`, and Python uses `skill_directories` and `mcp_servers`.

**Tool names.** The SDK exposes MCP tools as `<server-key>-<tool-name>`. Permission and tool filters use
`mcp:<server-key>-<tool-name>`. With the key `alpaca`:

| Name in the skills | Name in the Copilot SDK |
|---|---|
| `get_asset`, `get_all_assets` | `alpaca-get_asset`, `alpaca-get_all_assets` |
| `get_stock_snapshot`, `get_stock_bars` | `alpaca-get_stock_snapshot`, `alpaca-get_stock_bars` |
| `get_news`, `get_corporate_actions` | `alpaca-get_news`, `alpaca-get_corporate_actions` |
| `get_account_info`, `get_all_positions` | `alpaca-get_account_info`, `alpaca-get_all_positions` |
| `get_watchlists`, `create_watchlist`, `add_asset_to_watchlist_by_id` | `alpaca-get_watchlists`, `alpaca-create_watchlist`, `alpaca-add_asset_to_watchlist_by_id` |
| `place_stock_order` (audit only, after confirmation) | `alpaca-place_stock_order` |

The skills tell the model to use whichever prefixed name its tool list shows. For a read-only
deployment, keep `alpaca-place_stock_order`, `alpaca-close_position`, `alpaca-close_all_positions` and
`alpaca-cancel_all_orders` out of `Tools`. The audit then produces proposals only.

**No .NET SDK in the agent's sandbox.** Nothing more is needed: `get-valuekit.sh` downloads the
self-contained binary. Set `VALUEKIT_NO_DOWNLOAD=1` to forbid downloads and require `dotnet`.

## Maintainer checklist

1. **Release binaries.** Bump `Kit.Version` in `valuekit.cs`, then push a matching tag:
   `git tag valuekit-v0.2.0 && git push origin valuekit-v0.2.0`. `release-valuekit.yml` builds every
   platform and runs smoke tests on linux-x64 and osx-arm64. It then uploads the binaries plus
   `SHA256SUMS`.
2. **Data branch.** Add the repository secret `SEC_USER_AGENT` (your name and email; SEC's fair-access
   policy requires it). Then run `refresh-fundamentals` once by hand (Actions → Run workflow). After
   that it runs daily at 07:23 UTC. Edit `data/tickers.txt` on `main` to change the list.
3. **Forks.** Point the scripts at your copy with `VALUEKIT_RELEASE_URL` and `VALUEKIT_DATA_URL`.

## Environment variables

| Variable | Effect |
|---|---|
| `VALUEKIT_HOME` | The kit folder used by `get-valuekit` (default `./value-work/.kit`) |
| `VALUEKIT_RELEASE_URL` | Release download base (default `https://github.com/brendankowitz/financial-skills/releases/latest/download`) |
| `VALUEKIT_NO_DOWNLOAD=1` | Never download a binary; use `dotnet run` or report `none` |
| `VALUEKIT_DATA_URL` | Data branch base (default `https://raw.githubusercontent.com/brendankowitz/financial-skills/data`) |
| `VALUEKIT_CONFIG` | Path of the global config file (default `~/.config/valuekit/config.json`) |
| `SEC_USER_AGENT` | SEC contact. It overrides the stored config |
| `APCA_API_KEY_ID`, `APCA_API_SECRET_KEY` | Optional, for `valuekit bars` direct REST downloads |
