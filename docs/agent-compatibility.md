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
   - **Self-contained .NET binaries were rejected.** An earlier design used them, but they
     need a download from GitHub Releases. That download is impossible in no-network sandboxes, and
     it means running a fetched executable.
   - **`valuekit.cs` remains** as the .NET version and the reference for the tests.
2. **Both versions are tested against the same golden outputs.** `tests/valuekit/run_tests.py` runs the
   conformance cases in `tests/valuekit/cases.json` against either implementation. The cases cover the worked examples, refusals, ROIC fallback,
   forensics, screen, portfolio maths (including the speculation sleeve), `facts` and `implied`, the context contract, EDGAR parsing from trimmed SEC fixtures, the data branch, and
   config. The goldens come from `valuekit.cs`, and the Python port must match them, so the two cannot
   drift. CI (`test-valuekit.yml`) runs:
   - the C# version;
   - Python 3.9, 3.11 and 3.13 on Linux;
   - Python 3.12 on Windows and macOS.
3. **A self-contained skill bundle.** `tools/package_skills.py` builds `value-investing.zip`, with
   `SKILL.md`, `shared/` (including `valuekit.py`) and the four workflow skills inside one folder. That
   is the shape Claude.ai, the Claude API and other single-folder loaders expect. `package-skills.yml`
   builds it on every push to main and attaches it to `v*` releases.
4. **Fundamentals come from the data branch first.**
   - `refresh-fundamentals.yml` fetches SEC data nightly with the `SEC_USER_AGENT` secret and commits it
     to the `data` branch.
   - `valuekit fetch` reads `raw.githubusercontent.com/.../data/...` first and SEC EDGAR second.
   - In a no-network sandbox, the agent fetches the same URL with its own web-fetch tool and saves it.
5. **The Alpaca connector is the user's, set up beforehand.** The skills find it by tool name, check it
   is paper before any write, adapt to missing toolsets, and still work without it (see below).
6. **The SEC contact is stored once.** `valuekit config --sec-user-agent "Name email"` saves it, so it is
   not asked for in every session. Tickers on the data branch need no contact at all.

## The Alpaca connector is a prerequisite

The skills **rely on the agent already having an Alpaca connector**; they never install or configure
one. What that requirement means, per agent, as documented in December 2026:

**What Alpaca offers** (MCP server V2, [docs](https://docs.alpaca.markets/us/docs/agentic),
[README](https://github.com/alpacahq/alpaca-mcp-server)):

| Option | Paper | Live | Auth |
|---|---|---|---|
| Hosted | `https://paper-api.alpaca.markets/mcp` | `https://api.alpaca.markets/mcp` | Sign in with Alpaca (OAuth); no API-key option documented |
| Local (`uvx alpaca-mcp-server`, stdio) | Default (`ALPACA_PAPER_TRADE=true`) | `ALPACA_PAPER_TRADE=false` + live keys | API key and secret in the server's environment |

Alpaca's officially supported hosted clients are **Claude Code, Codex and Grok Build** (via its
`alpaca-plugins` marketplace); any other client uses the URL by hand. `ALPACA_TOOLSETS` can limit a
server to some tool groups. The tool names the skills use (`get_stock_snapshot`, `get_stock_bars`,
`get_news`, `get_asset`, `get_all_positions`, `place_stock_order`, ...) are all valid V2 names; V1
(before April 2026) differed in names and parameters.

**Per agent:**

| Agent | How the user provides the connector | Tool names the skills will see | Status |
|---|---|---|---|
| **Claude.ai / Claude Duet** | Settings → Connectors → Add custom connector with the paper URL, then sign in with Alpaca. Duet uses the account's connectors | `mcp__<connector name>__get_stock_snapshot` | Claude documents OAuth custom connectors ([help](https://support.claude.com/en/articles/11175166-get-started-with-custom-connectors-using-remote-mcp)); Alpaca does not list Claude.ai as a hosted client, so the OAuth sign-in is **unverified**. Fallback: the user runs the local server and exposes it as a connector, or uses Claude Code |
| **Claude Code** | `alpaca-plugins` marketplace → install `alpaca-trading` → `/mcp` to sign in. The plugin includes `alpaca-trading` (live) and `alpaca-trading-paper` | `mcp__alpaca-trading-paper__...` (and a live set) | Officially supported. With both present, the skills use the paper one only |
| **Claude API** (Skills + code execution) | The developer adds an MCP connector to the request (remote URL with a token) | Defined by the request | The hosted server needs OAuth, so the developer must obtain a token or host the local server remotely |
| **Copilot SDK agents** (e.g. "grokbot") | The host application configures `McpServers`: a local stdio server with **paper** API keys, or the hosted URL with an `Authorization` header | `<server-key>-get_stock_snapshot` | The SDK documents static headers but no OAuth flow ([docs](https://docs.github.com/en/copilot/how-tos/copilot-sdk/features/mcp)), so the local server with paper keys is the reliable option |
| **Grok (grok.com)** | grok.com/connectors → New Connector → Custom → paper URL → complete the auth flow ([xAI docs](https://docs.x.ai/grok/connectors)) | Prefixed per connector | Custom connectors need a paid plan; OAuth with Alpaca unverified |
| **Grok Build** | Alpaca's plugin (officially supported) or `grok mcp add` | Plugin-defined | Officially supported |
| **Grok Bot** | Settings → Plugins, or a custom server URL (third-party guide only) | Unknown | Unverified |

For the Copilot SDK, the host passes the server the same way as any MCP server:

```csharp
McpServers = new Dictionary<string, McpServerConfig>
{
    // Key "alpaca": tools surface as alpaca-get_stock_snapshot, ...
    ["alpaca"] = new McpStdioServerConfig
    {
        Command = "uvx",
        Args = new List<string> { "alpaca-mcp-server" },
        // Paper keys and ALPACA_PAPER_TRADE=true go in the server's environment, never in a prompt.
        Tools = new List<string> { "*" },
    },
},
```

For a read-only deployment, give the host an **allowlist of read tools** rather than a deny list, so a
tool added later is not allowed by default. Keep to tools such as `get_account_info`, `get_all_positions`
(a `trading` toolset tool in V2), `get_orders`, `get_asset`, `get_all_assets`, `get_clock`,
`get_stock_snapshot`, `get_stock_bars`, `get_news`, `get_corporate_actions` and `get_watchlists`. Or set
`ALPACA_TOOLSETS` to the read toolsets you need (`account`, `assets`, `stock-data`, `news`,
`corporate-actions`, `watchlists`) and leave out `trading`; note that this also removes
`get_all_positions` and `get_orders`, so the audit then needs a holdings CSV. The V2 toolsets are
`account`, `trading`, `watchlists`, `assets`, `stock-data`, `crypto-data`, `options-data`,
`corporate-actions`, `news`, `fixed-income-data` and `locates`. If you would rather block tools, block
them all: `place_stock_order`, `place_option_order`, `place_crypto_order`, `replace_order_by_id`,
`cancel_order_by_id`, `cancel_all_orders`, `close_position`, `close_all_positions`,
`exercise_options_position`, `create_watchlist`, `update_watchlist_by_id`, `delete_watchlist_by_id`,
`add_asset_to_watchlist_by_id`, `remove_asset_from_watchlist_by_id` and `update_account_config`. The
audit then only proposes trades.

**What the skills do with it** (`plugins/value-investing/shared/references/alpaca-connector.md`):

1. **Find it** by the bare tool name (`...get_stock_snapshot`), whatever the prefix.
2. **Paper check** (canonical rule: `alpaca-connector.md` section 3). Live evidence always wins:
   (a) if `get_account_info` returns an account number, `PA...` is paper and anything else is live;
   (b) else if the connector or server URL is known, `paper-api.alpaca.markets` is paper and
   `api.alpaca.markets` is live; (c) only if neither is available, a connector or server name containing
   "paper" counts as paper; (d) otherwise treat it as live: read-only, no watchlists or orders. The name
   never overrides (a) or (b). Some connectors, such as the Claude.ai Alpaca connector used during
   development, do not return the account number, so the name is often the only signal. It is still the
   weakest evidence. Naming the connector "Paper" is recommended (Alpaca's own plugin already does), but
   it is not proof.
3. **Check toolsets:** steps whose tools are missing are skipped or replaced, and the report says so.
4. **No connector:** the skills still run. Prices come from the user or cited web research,
   holdings from a CSV, and there are no orders or watchlists.

## Loading the skills, by agent

- **Claude.ai and Claude Duet:** upload `value-investing.zip` as a custom skill (Settings →
  Capabilities → Skills); Duet inherits the account's skills. Get the zip from a release or the
  `package-skills` workflow artifact, or run `python3 tools/package_skills.py`. The plain SKILL.md
  (`https://raw.githubusercontent.com/brendankowitz/financial-skills/main/plugins/value-investing/skills/value-investing/SKILL.md`)
  also works where the shell can reach GitHub.
- **Claude API:** upload the same zip through the Skills API. The container has no network: the
  calculator works offline, and fundamentals have to arrive through a tool (for example web fetch of the
  data-branch URL, saved into the container).
- **Copilot SDK:** point `SkillDirectories` at `plugins/value-investing/skills` (the SDK searches it
  recursively). In Node the option is `skillDirectories`, in Python `skill_directories`. The host needs
  `python3` on PATH.
- **Grok Build:** copy the skills (or the unzipped bundle) into `~/.grok/skills/` or `.grok/skills/`.
- **Grok Bot:** if it loads SKILL.md folders, upload the bundle; otherwise paste the entry skill's Steps
  3–4 as the skill text. Without a shell it runs in manual mode.

## Network hosts

| Host | Used for | Needed when |
|---|---|---|
| `raw.githubusercontent.com` | The data branch, and the entry SKILL.md | Fundamentals, unless the shell can reach SEC |
| `github.com`, `codeload.github.com` | Downloading the toolkit, pinned to a release tag (falls back to `main`) | Only when the bundle or the plugin is not installed |
| `data.sec.gov`, `www.sec.gov` | EDGAR fallback | Tickers missing from the data branch |
| The user's Alpaca connector (`paper-api.alpaca.markets` when hosted) | Prices, bars, news, assets, watchlists, paper orders | Reached by the agent platform, not the skill's shell |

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
| `APCA_DATA_URL` | Base URL for `valuekit bars` (default `https://data.alpaca.markets`) |
| `VALUEKIT_RETRY_SCALE` | Test-only multiplier for retry backoff (default 1) |
