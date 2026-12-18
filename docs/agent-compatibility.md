# Running value-investing outside a full plugin install

The plugin was built for Claude Code, Copilot CLI and Kimi Code, which install it whole. This page covers
agents that load **one skill folder** or run in a **sandbox**: Claude Duet, the Claude API's code execution,
GitHub Copilot SDK agents, and xAI's Grok Bot and Grok Build. It records what was researched (December
2026), what was decided, and how to set each agent up.

## Findings

| Agent | Loads skills how | Code runtime | Network from code | Sources |
|---|---|---|---|---|
| **Claude Duet** (Anthropic, GA 10 Dec 2026) | Inherits the skills, memory and connectors of the user's Claude account. It can also use Claude Marketplace plugins | Its own cloud VM with a browser. Secondary sources list shell execution, files and MCP | Has a browser and web access. The shell's egress is not documented | [CNBC](https://www.cnbc.com/2026/10/21/anthropic-preview-of-claude-duet-personal-ai-agent-take-on-muse-dots.html), [the-decoder](https://the-decoder.com/anthropic-officially-launches-claude-duet-in-more-than-150-countries-without-a-waitlist/), [vanja.io](https://vanja.io/claude-duet/), [ByteBridge](https://bytebridge.medium.com/personal-ai-agents-a-complete-guide-to-muse-dots-claude-duet-openclaw-hermes-and-the-internet-01e1133f0f0c) |
| **Claude.ai / Claude API skills** | An uploaded skill folder (a zip with SKILL.md at the top) | The code execution container: **Python 3.11** with common data libraries, 1 GiB RAM | API: **none** (no pip, no downloads). Claude.ai: allowed only when the account allows network egress | [code execution tool](https://platform.claude.com/docs/en/agents-and-tools/tool-use/code-execution-tool), [skills guide](https://platform.claude.com/docs/en/api/skills-guide), [Claude Science environments](https://claude.com/docs/claude-science/tools-and-environments) |
| **GitHub Copilot SDK agents** | `SkillDirectories` points at a parent folder, which the SDK searches recursively for SKILL.md | The host's shell. The SDK itself needs Node 18+, Python 3.8+, Go or .NET 8+ | Whatever the host allows | [copilot-sdk skills.md](https://github.com/github/copilot-sdk/blob/main/docs/features/skills.md), [mcp.md](https://github.com/github/copilot-sdk/blob/main/docs/features/mcp.md) |
| **Grok Build** (xAI CLI) | SKILL.md folders in `.grok/skills/`, `~/.grok/skills/` and `~/.agents/skills/`; MCP through `grok mcp add` | The local machine, sandboxed by Landlock or Seatbelt | Local | [developersdigest](https://www.developersdigest.tech/blog/grok-build-developer-guide-2026), [innFactory](https://innfactory.ai/en/ai-harness/grok-cli/) |
| **Grok Bot** (xAI app) | Unclear: sources disagree on whether it loads SKILL.md or only its own saved skills | Not documented | Not documented | [lightstate.ai](https://lightstate.ai/blog/grok-bot-templates-vs-claude-skills-vs-mcp-servers-2026-guide), [marketing-skills.com](https://marketing-skills.com/for/grok-bot) |

Several of these sources are secondary write-ups, which disagree on details. Duet in particular has no
public developer documentation yet ("no public API or SDK"). Re-check the table when vendors publish
documentation.

**"grokbot" in the original issue.** It was described as a Copilot SDK agent. Its repository was not
reachable from this work, and the public "Grok Bot" is xAI's app. So this page covers the Copilot SDK
setup and the Grok products, and the Copilot SDK setup applies to any agent built on that SDK.

## What was decided

1. **The calculator is a Python 3 standard-library script, `valuekit.py`.** Python 3 is the one runtime
   all these environments share:
   - Claude's code execution has Python 3.11 and no network to install anything;
   - Duet and the Copilot SDK hosts have a shell;
   - the .NET SDK is rarely present.

   The script uses no third-party packages, so it runs with no install step, offline, on 3.9 and later.
   - **PowerShell was rejected.** It is not installed in Linux sandboxes or in Claude's container.
   - **Self-contained .NET binaries were rejected.** The previous draft of this PR used them, but they
     need a download from GitHub Releases. That download is impossible in no-network sandboxes, and
     it means running a fetched executable.
   - **`valuekit.cs` remains** as the .NET version and the reference for the tests.
2. **Both versions are tested against the same golden outputs.** `tests/valuekit/run_tests.py` runs 61
   cases against either implementation. The cases cover the worked examples, refusals, ROIC fallback,
   forensics, screen, portfolio maths, EDGAR parsing from trimmed SEC fixtures, the data branch, and
   config. The goldens come from `valuekit.cs`, and the Python port must match them, so the two cannot
   drift. CI (`test-valuekit.yml`) runs:
   - the C# version;
   - Python 3.9, 3.11 and 3.13 on Linux;
   - Python 3.12 on Windows and macOS.
3. **A self-contained skill bundle.** `tools/package_skills.py` builds `value-investing.zip`, with
   `SKILL.md`, `shared/` (including `valuekit.py`) and the three workflow skills inside one folder. That
   is the shape Claude.ai, the Claude API and other single-folder loaders expect. `package-skills.yml`
   builds it on every push to main and attaches it to `v*` releases.
4. **Fundamentals come from the data branch first.**
   - `refresh-fundamentals.yml` fetches SEC data nightly with the `SEC_USER_AGENT` secret and commits it
     to the `data` branch.
   - `valuekit fetch` reads `raw.githubusercontent.com/.../data/...` first and SEC EDGAR second.
   - In a no-network sandbox, the agent fetches the same URL with its own web-fetch tool and saves it.
5. **The SEC contact is stored once.** `valuekit config --sec-user-agent "Name email"` saves it, so it is
   not asked for in every session. Tickers on the data branch need no contact at all.

## Setup by agent

### Claude Duet (and Claude.ai)

1. Download `value-investing.zip`, from the latest release or the `package-skills` workflow artifact.
   Or build it yourself with `python3 tools/package_skills.py`.
2. In Claude.ai, upload it as a custom skill (Settings → Capabilities → Skills). Duet inherits the
   account's skills.
3. Connect the Alpaca MCP server to a **paper** account as a connector.
4. Ask, for example: "Screen AAPL, KO, MSFT, JNJ and SNA for value." The skill finds `./shared/` next to
   itself, so nothing is downloaded. It writes the launcher `./value-work/.kit/vk`, then fetches
   fundamentals, gets prices with `get_stock_snapshot`, and runs `vk screen`.

**Without the bundle,** the plain SKILL.md
(`https://raw.githubusercontent.com/brendankowitz/financial-skills/main/plugins/value-investing/skills/value-investing/SKILL.md`)
also works where the shell can reach GitHub: Step 1 downloads the toolkit as text.

### Claude API (Skills plus code execution)

Upload the same zip through the Skills API. The container has no network:
- the skill's calculator works offline;
- fundamentals have to arrive through a tool, for example a web-fetch tool fetching the data-branch URL,
  with the result saved into the container;
- Alpaca data comes through the MCP connector.

### GitHub Copilot SDK agents

Clone the repo (or unzip the bundle) next to the agent. Point `SkillDirectories` at the folder that
contains the skill folders: `plugins/value-investing/skills`, or the unzipped bundle's parent folder.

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

A remote MCP server uses `type: "http"` with `url`, `headers` and `tools`. In Node the options are
`skillDirectories` and `mcpServers`; in Python they are `skill_directories` and `mcp_servers`. The host
needs `python3` on PATH for valuekit.

**Tool names.** The SDK exposes MCP tools as `<server-key>-<tool-name>`, and filters use
`mcp:<server-key>-<tool-name>`. With the key `alpaca`:

| Name in the skills | Name in the Copilot SDK |
|---|---|
| `get_asset`, `get_all_assets` | `alpaca-get_asset`, `alpaca-get_all_assets` |
| `get_stock_snapshot`, `get_stock_bars` | `alpaca-get_stock_snapshot`, `alpaca-get_stock_bars` |
| `get_news`, `get_corporate_actions` | `alpaca-get_news`, `alpaca-get_corporate_actions` |
| `get_account_info`, `get_all_positions` | `alpaca-get_account_info`, `alpaca-get_all_positions` |
| `get_watchlists`, `create_watchlist`, `add_asset_to_watchlist_by_id` | `alpaca-get_watchlists`, `alpaca-create_watchlist`, `alpaca-add_asset_to_watchlist_by_id` |
| `place_stock_order` (audit only, after confirmation) | `alpaca-place_stock_order` |

For a read-only deployment, keep these out of `Tools`; the audit then only proposes trades:
- `alpaca-place_stock_order`
- `alpaca-close_position`
- `alpaca-close_all_positions`
- `alpaca-cancel_all_orders`

### Grok Build

Copy or link `plugins/value-investing/skills/*` (or the unzipped bundle's `value-investing/` folder) into
`~/.grok/skills/` or a project's `.grok/skills/`. Add the Alpaca MCP server with `grok mcp add`. Python 3
on the machine runs valuekit.

### Grok Bot

The public sources disagree on whether it loads SKILL.md folders. If it does, upload the bundle as you
would for Claude.ai. If it only keeps its own saved skills, paste the entry SKILL.md's Steps 3 and 4 as
the skill text. With no shell, it runs in manual mode.

## Network hosts

| Host | Used for | Needed when |
|---|---|---|
| `raw.githubusercontent.com` | The data branch, and the entry SKILL.md | Fundamentals, unless the shell can reach SEC |
| `github.com`, `codeload.github.com` | Downloading the toolkit | Only when the bundle or the plugin is not installed |
| `data.sec.gov`, `www.sec.gov` | EDGAR fallback | Tickers missing from the data branch |
| Your Alpaca MCP server | Prices, bars, news, assets, watchlists, paper orders | Always |

## Maintainer checklist

1. **Data branch:** add the repository secret `SEC_USER_AGENT` ("Your Name your@email"; SEC's
   fair-access policy requires it). Run `refresh-fundamentals` once by hand; after that it runs daily
   at 07:23 UTC. Edit `data/tickers.txt` on `main` to change the list.
2. **Bundle release:** `git tag v0.2.0 && git push origin v0.2.0` attaches `value-investing.zip` to a
   release.
3. **When changing valuekit:**
   1. Change `valuekit.cs` and `valuekit.py` together.
   2. If the change is intended, regenerate the goldens with
      `python3 tests/valuekit/run_tests.py --impl cs --update-golden`.
   3. Run `--impl both`. CI fails if the two disagree.
4. **Forks:** point the scripts at your fork's data branch with `VALUEKIT_DATA_URL`.

## Environment variables

| Variable | Effect |
|---|---|
| `VALUEKIT_DATA_URL` | Base URL of the data branch (default `https://raw.githubusercontent.com/brendankowitz/financial-skills/data`) |
| `VALUEKIT_CONFIG` | Path of the global config file (default `~/.config/valuekit/config.json`) |
| `VALUEKIT_CACHE_DIR` | EDGAR response cache (default `~/.cache/valuekit/edgar`) |
| `VALUEKIT_SEC_URL` | Replaces both SEC hosts. Used by the offline tests |
| `SEC_USER_AGENT` | SEC contact. It overrides the stored config |
| `APCA_API_KEY_ID`, `APCA_API_SECRET_KEY` | Optional, for `valuekit bars` direct REST downloads |
