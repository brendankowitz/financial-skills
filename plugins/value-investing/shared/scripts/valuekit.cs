#!/usr/bin/env dotnet
#:property PublishAot=false
#:property Nullable=enable
#:property ImplicitUsings=enable
#:property InvariantGlobalization=true

// valuekit - deterministic calculators for the value-investing skills.
//
// Every command prints JSON on stdout. Exit codes: 0 = ok, 1 = usage error (message on stderr only), 2 = refused
// (insufficient/stale data, or no Alpaca keys for `bars`), 3 = error, or `fetch` got nothing (`fetch` exits 0 when at
// least one ticker was fetched; check its per-ticker rows).
// Nothing here places orders. Alpaca data is normally passed in as files the agent saved; the optional `bars` command
// reads Alpaca market data (read-only) directly.
//
//   dotnet run valuekit.cs -- edgar AAPL[,MSFT,...] [--tickers-file f] [--years 10] [--user-agent "Name email@x"] [--out-dir dir]
//                              [--replace-manual]
//   dotnet run valuekit.cs -- fetch AAPL[,MSFT,...] [--tickers-file f] [--out-dir dir] [--source auto|data|edgar] [--max-age-days 10]
//                              [--years 10] [--user-agent "Name email@x"] [--replace-manual]
//   dotnet run valuekit.cs -- config [--sec-user-agent "Name email@x"] [--local] [--clear]
//   dotnet run valuekit.cs -- version
//   dotnet run valuekit.cs -- stockval --equity 10 --apc 0.20 --rr 0.10 --payout 0.5 [--price 25]
//   dotnet run valuekit.cs -- facts AAPL|fundamentals.json [--user-agent "Name email@x"] [--out facts.json]   (description only, no valuation)
//   dotnet run valuekit.cs -- implied --price 50 --shares 1e9 [--net-cash 0] [--rr 0.10] [--terminal-multiple 15 | --terminal-growth 0.03]
//                              [--years 10] [--fcf F] [--revenue R [--margin-target 0.25] [--revenue-growth 0.30]]   (reverse DCF: what the
//                              price requires you to believe; never a fair value)
//   dotnet run valuekit.cs -- evaluate fundamentals.json --price 123.45 [--rr 0.10] [--context ctx.json] [--asof 2026-12-18]
//                              [--amendments file|dir | --no-amendments]
//   dotnet run valuekit.cs -- screen f1.json|dir ... --prices prices.json [--rr 0.10] [--band 0.15] [--rr-overrides f.json]
//                              [--asof 2026-12-18] [--amendments file|dir | --no-amendments]
//   dotnet run valuekit.cs -- portfolio portfolio.json --bars bars.json [--bars more-bars.json]
//   dotnet run valuekit.cs -- retro predictions/ --bars bars.json [--fundamentals dir] [--asof 2027-12-18] [--rr 0.10]
//                              (checks recorded predictions: price/return/fundamentals claims get SUPPORTED, REJECTED, PENDING
//                              or INCONCLUSIVE; text claims JUDGE)
//   dotnet run valuekit.cs -- bars AAPL,MSFT,SPY --out bars.json [--years 3] [--timeframe 1Week] [--feed iex]   (optional: direct
//                              Alpaca REST when APCA_API_KEY_ID/APCA_API_SECRET_KEY are set; otherwise save MCP get_stock_bars output)
//
// Fundamentals: `fetch`/`edgar` write <T>.fundamentals.json, which is never hand-edited. Hand-entered or researched values go
// in <T>.amendments.json beside it ({"ticker", "amendments": [{fy, field, value, source, date, note?, by?}]}); `evaluate` and
// `screen` apply it at run time and list every amended value. `fetch` never touches *.amendments.json and keeps a
// fundamentals file whose top-level "source" is "manual" (status kept-manual) unless --replace-manual is given.
//
// Environment: SEC_USER_AGENT (SEC contact), VALUEKIT_CONFIG (global config file), VALUEKIT_CACHE_DIR (EDGAR cache),
// VALUEKIT_DATA_URL (base URL of a data-branch mirror; unset by default, so `fetch` uses SEC EDGAR), VALUEKIT_SEC_URL (replaces both SEC hosts), APCA_API_KEY_ID,
// APCA_API_SECRET_KEY, APCA_DATA_URL (Alpaca market-data base URL), VALUEKIT_RETRY_SCALE (multiplies SEC/Alpaca retry
// back-off; default 1, tests use 0).
//
// valuekit.py next to this file is a Python 3 standard-library port for sandboxes without the .NET SDK. Both must
// produce the same JSON: tests/valuekit/run_tests.py checks them against shared golden files (generated from this file).
//
// Formulas and their provenance are documented in ../references/*.md. Educational use only - not financial advice.

using System.Globalization;
using System.Net.Http.Headers;
using System.Text.Json;
using System.Text.Json.Nodes;

var culture = (CultureInfo)CultureInfo.InvariantCulture.Clone();
culture.NumberFormat.PercentPositivePattern = 1; // "15%" rather than "15 %"
culture.NumberFormat.PercentNegativePattern = 1;
CultureInfo.DefaultThreadCurrentCulture = culture;
CultureInfo.CurrentCulture = culture;

try
{
    return await Cli.Run(args);
}
catch (RefusalException ex)
{
    if (ex.Scope is null) Out.Write(new { status = "refused", reason = ex.Message });
    else Out.Write(new { status = "refused", scope = ex.Scope, reason = ex.Message, reasons = ex.Reasons });
    return 2;
}
catch (UsageException ex)
{
    Console.Error.WriteLine(ex.Message);
    Console.Error.WriteLine(Cli.Usage);
    return 1;
}
catch (Exception ex)
{
    Out.Write(new { status = "error", reason = $"{ex.GetType().Name}: {ex.Message}" });
    return 3;
}

sealed class UsageException(string m) : Exception(m);
// With a scope, the refusal also carries "scope" and the individual "reasons" (e.g. "out-of-method": outside StockVal's scope).
sealed class RefusalException(string m, string? scope = null, IReadOnlyList<string>? reasons = null) : Exception(m)
{
    public string? Scope { get; } = scope;
    public IReadOnlyList<string> Reasons { get; } = reasons ?? [];
}

static class Cli
{
    public const string Usage = """
        usage:
          valuekit fetch <TICKER[,TICKER...]> [--tickers-file f] [--out-dir value-work/fundamentals] [--source auto|data|edgar] [--max-age-days 10] [--years 10] [--user-agent "Name email"] [--replace-manual]
          valuekit edgar <TICKER[,TICKER...]> [--tickers-file f] [--years 10] [--user-agent "Name email"] [--out-dir dir] [--replace-manual]
          valuekit stockval --equity E --apc A --rr R --payout P [--price P] [--gross-up 1.0]
          valuekit facts <TICKER|fundamentals.json> [--user-agent "Name email"] [--out facts.json]   (description only - not a valuation)
          valuekit implied --price P --shares N [--net-cash C] [--rr 0.10] [--terminal-multiple 15 | --terminal-growth 0.03] [--years 10] [--fcf F] [--revenue R [--margin-target m] [--revenue-growth g]]   (what the price requires you to believe - not a valuation)
          valuekit evaluate <fundamentals.json> --price P [--rr 0.10] [--context ctx.json] [--asof yyyy-MM-dd] [--amendments file|dir | --no-amendments]
          valuekit screen <fundamentals.json|dir...> --prices prices.json [--rr 0.10] [--band 0.15] [--rr-overrides f.json] [--asof yyyy-MM-dd] [--amendments file|dir | --no-amendments]
          valuekit portfolio <portfolio.json> --bars bars.json [--bars more.json ...]
          valuekit retro <prediction.json|dir...> --bars bars.json [--bars more.json ...] [--fundamentals dir] [--asof yyyy-MM-dd] [--rr 0.10] [--amendments file|dir | --no-amendments]
          valuekit bars <SYM[,SYM...]> --out bars.json [--years 3] [--timeframe 1Week] [--feed iex]   (needs APCA_API_KEY_ID / APCA_API_SECRET_KEY)
          valuekit config [--sec-user-agent "Name email"] [--local] [--clear]
          valuekit version
        fetch --source data needs VALUEKIT_DATA_URL (a data-branch mirror); --source auto uses it when set, otherwise SEC EDGAR
        exit codes: 0 ok, 1 usage, 2 refused, 3 error / fetch got nothing
        """;

    public static async Task<int> Run(string[] args)
    {
        if (args.Length == 0) throw new UsageException("missing command");
        var a = new Args(args.Skip(1).ToArray());
        switch (args[0].ToLowerInvariant())
        {
            case "edgar": await Edgar.Run(a); return 0;
            case "fetch": return await Fetch.Run(a);
            case "config": ConfigCmd.Run(a); return 0;
            case "version" or "--version": Out.Write(new { name = "valuekit", version = Kit.Version, runtime = System.Runtime.InteropServices.RuntimeInformation.FrameworkDescription, rid = System.Runtime.InteropServices.RuntimeInformation.RuntimeIdentifier }); return 0;
            case "stockval": StockValCmd.Run(a); return 0;
            case "facts": await Facts.Run(a); return 0;
            case "implied": Implied.Run(a); return 0;
            case "evaluate": Evaluate.Run(a); return 0;
            case "screen": Screen.Run(a); return 0;
            case "portfolio": Portfolio.Run(a); return 0;
            case "retro": Retro.Run(a); return 0;
            case "bars": await AlpacaBars.Run(a); return 0;
            default: throw new UsageException($"unknown command '{args[0]}'");
        }
    }
}

sealed class Args
{
    public readonly List<string> Positional = [];
    readonly Dictionary<string, List<string>> _opts = new(StringComparer.OrdinalIgnoreCase);

    // Options that never take a value, so `--replace-manual KO` keeps KO positional.
    static readonly HashSet<string> Flags = new(StringComparer.OrdinalIgnoreCase) { "local", "clear", "replace-manual", "no-amendments" };

    public Args(string[] args)
    {
        for (int i = 0; i < args.Length; i++)
        {
            if (args[i].StartsWith("--"))
            {
                var key = args[i][2..];
                var val = !Flags.Contains(key) && i + 1 < args.Length && !args[i + 1].StartsWith("--") ? args[++i] : "true";
                if (!_opts.TryGetValue(key, out var list)) _opts[key] = list = [];
                list.Add(val);
            }
            else Positional.Add(args[i]);
        }
    }

    public string? Str(string k) => _opts.TryGetValue(k, out var v) ? v[^1] : null;
    public IReadOnlyList<string> All(string k) => _opts.TryGetValue(k, out var v) ? v : [];
    public double? Num(string k) => Str(k) is { } s ? Num(k, s) : null;
    public int Int(string k, int def) => Str(k) is { } s ? int.Parse(s, CultureInfo.InvariantCulture) : def;
    public double Req(string k) => Num(k) ?? throw new UsageException($"--{k} is required");

    static double Num(string k, string s)
    {
        s = s.Trim();
        bool pct = s.EndsWith('%');
        if (pct) s = s[..^1];
        if (!double.TryParse(s, NumberStyles.Float, CultureInfo.InvariantCulture, out var d))
            throw new UsageException($"--{k}: '{s}' is not a number");
        return pct ? d / 100 : d;
    }
}

// ---------------------------------------------------------------------------------------------
// Setup helpers: version, ticker lists, stored SEC contact, data-branch fetch
// ---------------------------------------------------------------------------------------------

static class Kit
{
    public const string Version = "0.2.0";
    // Base URL of a data-branch mirror (fundamentals/<T>.fundamentals.json); there is no default, so `fetch` uses SEC EDGAR.
    public static string? DataUrl => Environment.GetEnvironmentVariable("VALUEKIT_DATA_URL")?.TrimEnd('/') is { Length: > 0 } u ? u : null;
    // VALUEKIT_SEC_URL replaces both SEC hosts (used by the offline tests); VALUEKIT_CACHE_DIR moves the EDGAR cache.
    public static string SecWww => Environment.GetEnvironmentVariable("VALUEKIT_SEC_URL")?.TrimEnd('/') is { Length: > 0 } u ? u : "https://www.sec.gov";
    public static string SecData => Environment.GetEnvironmentVariable("VALUEKIT_SEC_URL")?.TrimEnd('/') is { Length: > 0 } u ? u : "https://data.sec.gov";
    public static readonly JsonSerializerOptions FileJson = new() { WriteIndented = true, Encoder = System.Text.Encodings.Web.JavaScriptEncoder.UnsafeRelaxedJsonEscaping };

    public static string GlobalConfigPath =>
        Environment.GetEnvironmentVariable("VALUEKIT_CONFIG") is { Length: > 0 } p ? p
        : Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.UserProfile), ".config", "valuekit", "config.json");
    public static string LocalConfigPath => Path.Combine(Directory.GetCurrentDirectory(), "value-work", ".kit", "config.json");

    /// <summary>Back-off before an SEC/Alpaca retry, scaled by VALUEKIT_RETRY_SCALE (default 1; the tests set 0).</summary>
    public static Task RetryDelay(double seconds)
    {
        var scale = double.TryParse(Environment.GetEnvironmentVariable("VALUEKIT_RETRY_SCALE")?.Trim(), NumberStyles.Float, CultureInfo.InvariantCulture, out var s)
            && double.IsFinite(s) && s >= 0 ? s : 1.0;
        return Task.Delay(TimeSpan.FromSeconds(seconds * scale));
    }

    /// <summary>A usage problem's own message, otherwise "Type: message".</summary>
    public static string Describe(Exception ex) => ex is UsageException ? ex.Message : $"{ex.GetType().Name}: {ex.Message}";

    /// <summary>Tickers from positional args (comma or space separated) plus --tickers-file (one per line, '#' comments, commas allowed).</summary>
    public static List<string> Tickers(Args a, string cmd)
    {
        var raw = new List<string>(a.Positional);
        if (a.Str("tickers-file") is { } tf)
        {
            if (!File.Exists(tf)) throw new UsageException($"--tickers-file: '{tf}' not found");
            raw.AddRange(File.ReadAllLines(tf).Select(l => l.Split('#')[0]));
        }
        var tickers = raw.SelectMany(p => p.Split([',', ' ', '\t'], StringSplitOptions.RemoveEmptyEntries | StringSplitOptions.TrimEntries))
                         .Select(t => t.ToUpperInvariant()).Distinct().ToList();
        if (tickers.Count == 0) throw new UsageException($"{cmd}: ticker required (positional or --tickers-file)");
        foreach (var t in tickers)
            if (t.Length > 12 || !t.All(c => char.IsAsciiLetterOrDigit(c) || c is '.' or '-'))
                throw new UsageException($"{cmd}: '{t}' is not a valid ticker");
        return tickers;
    }

    public static JsonObject LoadConfig(string path)
    {
        if (!File.Exists(path)) return [];
        try { return JsonNode.Parse(File.ReadAllText(path)) as JsonObject ?? throw new UsageException($"{path}: expected a JSON object"); }
        catch (JsonException ex) { throw new UsageException($"{path}: invalid JSON ({ex.Message}) - fix or delete it"); }
    }

    /// <summary>SEC contact, first match wins: --user-agent, SEC_USER_AGENT, ./value-work/.kit/config.json, ~/.config/valuekit/config.json.</summary>
    public static (string? value, string source) SecUserAgent(Args a)
    {
        if (a.Str("user-agent") is { Length: > 0 } f) return (Checked(f, "--user-agent"), "--user-agent");
        if (Environment.GetEnvironmentVariable("SEC_USER_AGENT") is { Length: > 0 } e) return (Checked(e, "SEC_USER_AGENT"), "SEC_USER_AGENT");
        foreach (var p in new[] { LocalConfigPath, GlobalConfigPath })
            if (LoadConfig(p)["secUserAgent"]?.ToString() is { Length: > 0 } c) return (Checked(c, p), p);
        return (null, "none");
    }

    public static string Checked(string ua, string from)
    {
        ua = ua.Trim();
        var at = ua.LastIndexOf('@');
        if (at <= 0 || at == ua.Length - 1 || !ua.Contains(' '))
            throw new UsageException($"{from}: SEC User-Agent must be a name plus contact email, e.g. \"Jane Doe jane@domain.com\"");
        if (ua.Contains("example.com", StringComparison.OrdinalIgnoreCase) || ua.Contains("your@", StringComparison.OrdinalIgnoreCase))
            throw new UsageException($"{from}: '{ua}' is a placeholder - ask the user for their real name and email");
        return ua;
    }
}

static class ConfigCmd
{
    public static void Run(Args a)
    {
        var path = a.Str("local") == "true" ? Kit.LocalConfigPath : Kit.GlobalConfigPath;
        if (a.Str("clear") == "true")
        {
            var cfg = Kit.LoadConfig(path);
            cfg.Remove("secUserAgent");
            Save(path, cfg);
        }
        else if (a.Str("sec-user-agent") is { } ua)
        {
            if (ua == "true") throw new UsageException("--sec-user-agent needs a value");
            var cfg = Kit.LoadConfig(path);
            cfg["secUserAgent"] = Kit.Checked(ua, "--sec-user-agent");
            Save(path, cfg);
        }
        var (value, source) = Kit.SecUserAgent(new Args([]));
        Out.Write(new
        {
            status = "ok", version = Kit.Version,
            secUserAgent = value, secUserAgentSource = source,
            localConfig = Kit.LocalConfigPath, globalConfig = Kit.GlobalConfigPath,
            dataUrl = Kit.DataUrl,
        });
    }

    static void Save(string path, JsonObject cfg)
    {
        Directory.CreateDirectory(Path.GetDirectoryName(path)!);
        File.WriteAllText(path, cfg.ToJsonString(Kit.FileJson));
    }
}

/// <summary>
/// Fundamentals for the skills from SEC EDGAR, or first from a data-branch mirror when VALUEKIT_DATA_URL is set (EDGAR then
/// fills tickers missing there or older than --max-age-days). A hand-built file ("source": "manual") is kept, never
/// overwritten or renamed, unless --replace-manual; *.amendments.json files are never read or written.
/// </summary>
static class Fetch
{
    public static async Task<int> Run(Args a)
    {
        var tickers = Kit.Tickers(a, "fetch");
        var outDir = a.Str("out-dir") ?? Path.Combine("value-work", "fundamentals");
        var source = (a.Str("source") ?? "auto").ToLowerInvariant();
        if (source is not ("auto" or "data" or "edgar")) throw new UsageException("--source must be auto, data or edgar");
        var maxAge = TimeSpan.FromDays(a.Int("max-age-days", 10));
        var years = a.Int("years", 10);
        if (a.Str("user-agent") is { Length: > 0 } uaArg)
            Kit.Checked(uaArg, "--user-agent"); // a bad command-line value is a usage error, not a per-ticker failure
        var baseUrl = Kit.DataUrl;
        if (source == "data" && baseUrl is null)
            throw new UsageException("--source data needs VALUEKIT_DATA_URL (base URL of a data-branch mirror); without it use --source auto or edgar");
        bool replaceManual = a.Str("replace-manual") == "true";
        Directory.CreateDirectory(outDir);

        var results = new JsonArray();
        var pending = new List<string>();
        foreach (var t in tickers)
        {
            var path = Path.Combine(outDir, $"{t}.fundamentals.json");
            if (!replaceManual && IsManual(path)) results.Add(KeptManual(t, path));
            else pending.Add(t);
        }
        var needEdgar = new List<(string ticker, string why)>();
        if (source == "edgar") needEdgar.AddRange(pending.Select(t => (t, "--source edgar")));
        else if (baseUrl is null) needEdgar.AddRange(pending.Select(t => (t, "no data branch configured (VALUEKIT_DATA_URL unset)")));
        else
        {
            using var http = new HttpClient { Timeout = TimeSpan.FromSeconds(30) };
            http.DefaultRequestHeaders.TryAddWithoutValidation("User-Agent", $"valuekit/{Kit.Version}");
            foreach (var t in pending)
            {
                string? why;
                // e.g. the copy cannot be written: try EDGAR, as for any unusable copy
                try { why = await TryDataBranch(http, baseUrl, t, outDir, maxAge, results); }
                catch (Exception ex) when (ex is not UsageException) { why = $"data branch copy unusable ({ex.GetType().Name}: {ex.Message})"; }
                if (why is not null) needEdgar.Add((t, why));
            }
        }

        if (needEdgar.Count > 0)
        {
            // Failures from here on (stored SEC contact unusable, SEC unreachable or refusing) cost only the tickers still
            // missing: the rows already fetched are kept and reported.
            string? ua = null, uaError = null;
            if (source != "data")
            {
                try { ua = Kit.SecUserAgent(a).value; }
                catch (Exception ex) { uaError = Kit.Describe(ex); } // an invalid SEC_USER_AGENT or config file
            }
            if (uaError is not null)
            {
                foreach (var (t, why) in needEdgar)
                    results.Add(new JsonObject { ["ticker"] = t, ["status"] = "error", ["reason"] = $"SEC contact unusable: {uaError}", ["dataBranch"] = why });
            }
            else if (ua is null)
            {
                foreach (var (t, why) in needEdgar)
                    results.Add(new JsonObject
                    {
                        ["ticker"] = t, ["status"] = source == "data" ? "missing" : "needs-sec-contact", ["dataBranch"] = why,
                        ["reason"] = source == "data" ? "data branch copy unusable (see dataBranch) and --source data rules out EDGAR" :
                            "not on the data branch and no SEC contact stored: ask the user for name + email, then `valuekit config --sec-user-agent \"Name email\"`",
                    });
            }
            else
            {
                JsonArray edgar;
                try { edgar = await Edgar.FetchMany(needEdgar.Select(x => x.ticker).ToList(), ua, years, outDir); }
                catch (Exception ex) when (ex is not UsageException) // e.g. company_tickers.json could not be fetched
                {
                    edgar = new JsonArray(needEdgar.Select(x => (JsonNode?)new JsonObject
                        { ["ticker"] = x.ticker, ["status"] = "error", ["reason"] = $"EDGAR unavailable: {Kit.Describe(ex)}" }).ToArray());
                }
                foreach (var r in edgar)
                {
                    var t = r!["ticker"]!.ToString();
                    r["dataBranch"] = needEdgar.First(x => x.ticker == t).why;
                    results.Add(r.DeepClone());
                }
            }
        }

        // keep the caller's ticker order
        var ordered = new JsonArray(tickers.Select(t => results.First(r => r!["ticker"]!.ToString() == t)!.DeepClone()).ToArray());
        foreach (var r in ordered)
            if (r!["status"]!.ToString() is not ("ok" or "kept-manual")) SetAsidePrevious(r.AsObject(), outDir);
        int ok = ordered.Count(r => r!["status"]!.ToString() is "ok" or "kept-manual");
        Out.Write(new JsonObject
        {
            ["status"] = ok == tickers.Count ? "ok" : ok == 0 ? "failed" : "partial",
            ["outDir"] = outDir, ["ok"] = ok, ["requested"] = tickers.Count, ["results"] = ordered,
        });
        return ok == 0 ? 3 : 0;
    }

    /// <summary>A failed ticker must not leave an older file where `screen` would silently pick it up: rename it to .stale.
    /// A manual file (only reached with --replace-manual) is hand work and stays where it is.</summary>
    static void SetAsidePrevious(JsonObject row, string outDir)
    {
        var path = Path.Combine(outDir, $"{row["ticker"]}.fundamentals.json");
        if (!File.Exists(path)) return;
        if (IsManual(path))
        {
            row["previousFile"] = $"kept {path}: manual fundamentals file, not renamed";
            return;
        }
        try
        {
            File.Move(path, path + ".stale", overwrite: true);
            row["previousFile"] = $"renamed to {path}.stale";
        }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException)
        {
            row["previousFile"] = $"could not rename {path} ({ex.GetType().Name}: {ex.Message}) - delete it before screening";
        }
    }

    /// <summary>A fundamentals file built by hand (top-level "source": "manual"); unreadable or invalid files are not manual.</summary>
    public static JsonObject KeptManual(string ticker, string path) => new()
    {
        ["ticker"] = ticker, ["status"] = "kept-manual", ["file"] = path,
        ["reason"] = "manual fundamentals file kept; delete it or pass --replace-manual to refetch",
    };

    public static bool IsManual(string path)
    {
        if (!File.Exists(path)) return false;
        try
        {
            return JsonNode.Parse(File.ReadAllText(path)) is JsonObject o && o["source"] is JsonValue v && v.TryGetValue<string>(out var src)
                && string.Equals(src, "manual", StringComparison.OrdinalIgnoreCase);
        }
        catch (Exception ex) when (ex is JsonException or IOException or UnauthorizedAccessException) { return false; }
    }

    /// <summary>Tickers as SEC and the data branch write them (BRK-B) or as users do (BRK.B): dots and dashes are the same.</summary>
    public static bool SameTicker(string a, string b) => string.Equals(a.Replace('.', '-'), b.Replace('.', '-'), StringComparison.OrdinalIgnoreCase);

    /// <summary>Returns null when the file was written, otherwise why the data branch could not be used.</summary>
    static async Task<string?> TryDataBranch(HttpClient http, string baseUrl, string ticker, string outDir, TimeSpan maxAge, JsonArray results)
    {
        var url = $"{baseUrl}/fundamentals/{ticker.Replace('.', '-')}.fundamentals.json";
        string body;
        try
        {
            using var resp = await http.GetAsync(url);
            if (resp.StatusCode == System.Net.HttpStatusCode.NotFound) return "not on data branch (404)";
            if (!resp.IsSuccessStatusCode) return $"data branch HTTP {(int)resp.StatusCode}";
            body = await resp.Content.ReadAsStringAsync();
        }
        catch (Exception ex) when (ex is HttpRequestException or TaskCanceledException)
        {
            return $"data branch unreachable ({ex.GetType().Name}: {ex.Message})";
        }

        JsonNode? n;
        try { n = JsonNode.Parse(body); }
        catch (JsonException) { return "data branch file is not valid JSON"; }
        if (n is not JsonObject) return "data branch file is not a JSON object";
        if (n["ticker"]?.ToString() is not { } tk || !SameTicker(tk, ticker))
            return "data branch file has the wrong or no ticker";
        if (n["years"] is not JsonArray { Count: > 0 }) return "data branch file has no years";
        if (n["fetchedAt"]?.ToString() is not { } fa || !DateTime.TryParse(fa, CultureInfo.InvariantCulture, DateTimeStyles.AdjustToUniversal | DateTimeStyles.AssumeUniversal, out var fetched))
            return "data branch file has no fetchedAt";
        var age = DateTime.UtcNow - fetched;
        if (age > maxAge) return $"data branch copy is {age.TotalDays:F0} days old (max {maxAge.TotalDays:F0})";

        var path = Path.Combine(outDir, $"{ticker}.fundamentals.json");
        await File.WriteAllTextAsync(path, n.ToJsonString(Kit.FileJson));
        results.Add(new JsonObject
        {
            ["ticker"] = ticker, ["status"] = "ok", ["source"] = "data-branch", ["file"] = path, ["fetchedAt"] = fa,
            ["years"] = ((JsonArray)n["years"]!).Count,
            ["notes"] = n["notes"] is JsonArray notes ? notes.DeepClone() : new JsonArray(),
        });
        return null;
    }
}

// ---------------------------------------------------------------------------------------------
// Data model
// ---------------------------------------------------------------------------------------------

static class K
{
    public const string Revenue = "revenue", GrossProfit = "grossProfit", OperatingIncome = "operatingIncome",
        NetIncome = "netIncome", UnusualItems = "unusualItems", DividendsPaid = "dividendsPaid", Buybacks = "buybacks",
        ShareIssuance = "shareIssuance", TotalAssets = "totalAssets", CurrentAssets = "currentAssets",
        CurrentLiabilities = "currentLiabilities", TotalLiabilities = "totalLiabilities", Equity = "equity",
        RetainedEarnings = "retainedEarnings", Cash = "cash", TotalDebt = "totalDebt", LongTermDebt = "longTermDebt",
        InterestExpense = "interestExpense", Cfo = "cfo", Capex = "capex", Receivables = "receivables", Ppe = "ppe",
        Depreciation = "depreciation", Sga = "sga", SharesDiluted = "sharesDiluted",
        ShareBasedComp = "shareBasedCompensation";

    public static readonly string[] All =
    [
        Revenue, GrossProfit, OperatingIncome, NetIncome, UnusualItems, DividendsPaid, Buybacks, ShareIssuance,
        TotalAssets, CurrentAssets, CurrentLiabilities, TotalLiabilities, Equity, RetainedEarnings, Cash, TotalDebt,
        LongTermDebt, InterestExpense, Cfo, Capex, ShareBasedComp, Receivables, Ppe, Depreciation, Sga, SharesDiluted,
    ];

    // Cash-flow lines carried for the months since the latest fiscal year (`interim`).
    public static readonly string[] InterimKeys = [Cfo, Capex, ShareBasedComp];

    // Fields whose absence lowers data-completeness confidence.
    public static readonly string[] Core =
    [
        Revenue, OperatingIncome, NetIncome, Equity, TotalAssets, TotalLiabilities, TotalDebt, Cash, Cfo, Capex, DividendsPaid, SharesDiluted,
    ];
}

sealed class Year
{
    public string Fy = "";
    public DateTime? End;
    public string? Accn; // accession of the company's first 10-K that reported this fiscal year (seasoning rule)
    public bool AddedByAmendment; // year created by an amendment: never counts toward the method-scope track record
    public readonly Dictionary<string, double?> V = new();
    public double? this[string k] { get => V.TryGetValue(k, out var v) ? v : null; set => V[k] = value; }
}

/// <summary>Cash-flow lines from the newest 10-Q: the months since the latest fiscal year end (Current) and the same months a
/// year earlier (Prior). Fiscal year + current - prior = trailing twelve months.</summary>
sealed class Interim
{
    public DateTime? Start;
    public DateTime End;
    public readonly Dictionary<string, double?> Current = new(), Prior = new();

    public static Interim? Load(JsonNode? node, List<string> notes)
    {
        if (node is not JsonObject n) return null;
        DateTime? Date(string key) => DateTime.TryParse(n[key]?.ToString(), CultureInfo.InvariantCulture, DateTimeStyles.AdjustToUniversal, out var d) ? d : null;
        if (Date("end") is not { } end) { notes.Add("interim: no usable 'end' date - ignored"); return null; }
        var it = new Interim { Start = Date("start"), End = end };
        foreach (var (name, part) in new[] { ("current", it.Current), ("prior", it.Prior) })
            foreach (var k in K.InterimKeys)
            {
                var x = (n[name] as JsonObject)?[k];
                part[k] = J.Num(x);
                if (J.Unparseable(x)) notes.Add($"interim.{name}.{k} value '{x}' is not a number and was ignored - fix the input");
            }
        return it;
    }

    public JsonObject ToJson()
    {
        static JsonObject Part(Dictionary<string, double?> part) => new(K.InterimKeys.Select(k => KeyValuePair.Create(k, (JsonNode?)part.GetValueOrDefault(k))));
        return new JsonObject { ["start"] = Start?.ToString("yyyy-MM-dd"), ["end"] = End.ToString("yyyy-MM-dd"), ["current"] = Part(Current), ["prior"] = Part(Prior) };
    }
}

sealed class Fundamentals
{
    public string Ticker = "", Name = "", Currency = "USD", Source = "";
    public string? Cik, SicDescription, FetchedAt;
    public int? Sic;
    public bool IsFinancial;
    public double? SharesOutstanding;
    public List<Year> Years = []; // ascending by fiscal year
    public Interim? Interim; // null when no 10-Q follows the latest fiscal year
    public List<string> Notes = [];
    public List<JsonObject> Amendments = []; // applied amendments: {fy, field, from, to, source, date}
    public bool IsManual => string.Equals(Source, "manual", StringComparison.OrdinalIgnoreCase);

    public static Fundamentals Load(string path)
    {
        var n = JsonNode.Parse(File.ReadAllText(path)) ?? throw new UsageException($"{path}: empty JSON");
        var f = new Fundamentals
        {
            Ticker = n["ticker"]?.GetValue<string>() ?? TickerFromFileName(path),
            Name = n["name"]?.GetValue<string>() ?? "",
            Cik = n["cik"]?.ToString(),
            Currency = n["currency"]?.GetValue<string>() ?? "USD",
            Source = n["source"]?.GetValue<string>() ?? "",
            FetchedAt = n["fetchedAt"]?.ToString(),
            Sic = J.Int(n["sic"]),
            SicDescription = n["sicDescription"]?.ToString(),
            IsFinancial = J.Bool(n["isFinancial"], "isFinancial") ?? false,
            SharesOutstanding = J.Num(n["sharesOutstanding"]),
        };
        if (n["notes"] is JsonArray notes) f.Notes.AddRange(notes.Select(x => x!.ToString()));
        foreach (var y in n["years"]?.AsArray() ?? [])
        {
            if (y is null) continue;
            var yr = new Year { Fy = y["fy"]?.ToString() ?? "", Accn = y["accn"]?.ToString() };
            if (y["end"]?.ToString() is { } e && DateTime.TryParse(e, CultureInfo.InvariantCulture, DateTimeStyles.AdjustToUniversal, out var d)) yr.End = d;
            else if (int.TryParse(yr.Fy, out var fyNum) && fyNum is > 1900 and < 2200)
            {
                yr.End = new DateTime(fyNum, 12, 31);
                f.Notes.Add($"FY{yr.Fy}: 'end' {(y["end"] is null ? "missing" : $"'{y["end"]}' unparseable")} - assumed {fyNum}-12-31 for ordering and staleness checks");
            }
            else f.Notes.Add($"year '{yr.Fy}': no usable 'end' date or numeric 'fy' - ordering and staleness cannot be checked");
            foreach (var k in K.All)
            {
                yr[k] = J.Num(y[k]);
                if (J.Unparseable(y[k])) f.Notes.Add($"FY{yr.Fy}: {k} value '{y[k]}' is not a number and was ignored - fix the input");
            }
            f.Years.Add(yr);
        }
        f.Years = f.Years.OrderBy(y => y.End ?? DateTime.MinValue).ThenBy(y => y.Fy).ToList();
        f.Interim = Interim.Load(n["interim"], f.Notes);
        return f;
    }

    // "AAPL.fundamentals.json" -> "AAPL" (the naming used by fetch/edgar); any other file loses only its extension.
    static string TickerFromFileName(string path)
    {
        const string suffix = ".fundamentals.json";
        var name = Path.GetFileName(path);
        var stem = name.EndsWith(suffix, StringComparison.OrdinalIgnoreCase) ? name[..^suffix.Length] : Path.GetFileNameWithoutExtension(name);
        return stem.ToUpperInvariant();
    }

    public JsonObject ToJson() => new()
    {
        ["ticker"] = Ticker, ["name"] = Name, ["cik"] = Cik, ["sic"] = Sic, ["sicDescription"] = SicDescription,
        ["isFinancial"] = IsFinancial, ["currency"] = Currency, ["sharesOutstanding"] = SharesOutstanding,
        ["source"] = Source, ["fetchedAt"] = FetchedAt,
        ["notes"] = new JsonArray(Notes.Select(x => (JsonNode?)x).ToArray()),
        ["years"] = new JsonArray(Years.Select(y =>
        {
            var o = new JsonObject { ["fy"] = y.Fy, ["end"] = y.End?.ToString("yyyy-MM-dd"), ["accn"] = y.Accn };
            foreach (var k in K.All) o[k] = y[k];
            return (JsonNode?)o;
        }).ToArray()),
        ["interim"] = Interim?.ToJson(),
    };
}

/// <summary>
/// &lt;T&gt;.amendments.json: hand-entered or researched per-year values, kept apart from the fetched fundamentals file (which a
/// later fetch replaces) and applied at run time by `evaluate` and `screen`. Each entry needs a source and a date; a fiscal
/// year missing from the fundamentals is refused, except in a manual fundamentals file, which gains the year.
/// </summary>
static class Amendments
{
    // Field "end" carries a date (End); every other field a number or null (Value).
    public sealed record Entry(int Index, string Fy, string Field, double? Value, DateTime? End, string Source, string Date);
    public sealed record Doc(string Path, string Ticker, List<Entry> Entries);

    /// <summary>--no-amendments: off; --amendments file|dir: there; neither: beside each fundamentals file.</summary>
    public static (bool off, string? arg) Option(Args a)
    {
        bool off = a.Str("no-amendments") == "true";
        var arg = a.Str("amendments");
        if (off && arg is not null) throw new UsageException("--amendments and --no-amendments cannot be combined");
        if (arg == "true") throw new UsageException("--amendments needs a file or directory");
        if (arg is not null && !Directory.Exists(arg) && !File.Exists(arg)) throw new UsageException($"--amendments: '{arg}' not found");
        return (off, arg);
    }

    /// <summary>The amendments file for one fundamentals file, or null when there is none. KO.fundamentals.json pairs with
    /// KO.amendments.json; any other file name with &lt;ticker&gt;.amendments.json.</summary>
    public static string? PathFor(string fundamentalsPath, string ticker, string? arg)
    {
        const string suffix = ".fundamentals.json";
        var name = Path.GetFileName(fundamentalsPath);
        name = (name.EndsWith(suffix, StringComparison.OrdinalIgnoreCase) ? name[..^suffix.Length] : ticker) + ".amendments.json";
        if (arg is not null && !Directory.Exists(arg)) return arg;
        var p = Path.Combine(arg ?? Path.GetDirectoryName(fundamentalsPath) ?? "", name);
        return File.Exists(p) ? p : null;
    }

    public static bool IsAmendmentsFile(string path) => path.EndsWith(".amendments.json", StringComparison.OrdinalIgnoreCase);

    /// <summary>Reads and validates a file; any malformed entry is a usage error naming it.</summary>
    public static Doc Load(string path)
    {
        JsonNode? n;
        try { n = JsonNode.Parse(File.ReadAllText(path)); }
        catch (JsonException ex) { throw new UsageException($"{path}: invalid JSON ({ex.Message})"); }
        if (n is not JsonObject o) throw new UsageException($"{path}: expected a JSON object {{\"ticker\": ..., \"amendments\": [...]}}");
        var ticker = J.Str(o["ticker"])?.Trim();
        if (string.IsNullOrEmpty(ticker)) throw new UsageException($"{path}: \"ticker\" is required");
        if (o["amendments"] is not JsonArray arr) throw new UsageException($"{path}: \"amendments\" must be an array");
        var entries = new List<Entry>();
        for (int i = 0; i < arr.Count; i++)
        {
            var where = $"{path}: amendments[{i}]";
            if (arr[i] is not JsonObject e) throw new UsageException($"{where} must be an object");
            var fy = J.Str(e["fy"])?.Trim();
            if (string.IsNullOrEmpty(fy)) throw new UsageException($"{where}: \"fy\" is required");
            var field = J.Str(e["field"]);
            if (field is null || (field != "end" && !K.All.Contains(field)))
                throw new UsageException($"{where} (FY{fy}): \"field\" must be end or one of {string.Join(", ", K.All)}");
            where = $"{path}: amendments[{i}] (FY{fy} {field})";
            if (!e.ContainsKey("value")) throw new UsageException($"{where}: \"value\" is required (null blanks the value)");
            double? value = null;
            DateTime? end = null;
            if (field == "end")
            {
                // Parsed as Fundamentals.Load parses a year's end.
                if (J.Str(e["value"]) is not { } es || !DateTime.TryParse(es, CultureInfo.InvariantCulture, DateTimeStyles.AdjustToUniversal, out var ed))
                    throw new UsageException($"{where}: value '{e["value"]}' is not a date (use yyyy-MM-dd; an end cannot be blanked)");
                end = ed;
            }
            else value = e["value"] is null ? null : J.Num(e["value"]) ?? throw new UsageException($"{where}: value '{e["value"]}' is not a number");
            var source = J.Str(e["source"])?.Trim();
            if (string.IsNullOrEmpty(source)) throw new UsageException($"{where}: \"source\" is required (the filing, page or URL the value comes from)");
            var date = J.Str(e["date"])?.Trim();
            if (string.IsNullOrEmpty(date)) throw new UsageException($"{where}: \"date\" is required (yyyy-MM-dd the value was recorded)");
            if (!DateTime.TryParse(date, CultureInfo.InvariantCulture, DateTimeStyles.AdjustToUniversal | DateTimeStyles.AssumeUniversal, out _))
                throw new UsageException($"{where}: date '{date}' is not a date (use yyyy-MM-dd)");
            entries.Add(new Entry(i, fy, field, value, end, source, date));
        }
        return new Doc(path, ticker, entries);
    }

    public static bool For(Doc d, Fundamentals f) => Fetch.SameTicker(d.Ticker, f.Ticker);

    /// <summary>Applies every entry in file order (a later entry for the same value wins; both are listed). A fiscal year
    /// the file lacks is a refusal, checked before anything changes; a manual file gains the year instead.</summary>
    public static void Apply(Fundamentals f, Doc d)
    {
        if (!For(d, f)) throw new UsageException($"{d.Path}: ticker '{d.Ticker}' does not match the fundamentals ticker '{f.Ticker}'");
        if (!f.IsManual)
            foreach (var e in d.Entries.Where(e => f.Years.All(y => y.Fy != e.Fy)))
                throw new RefusalException($"{f.Ticker}: {d.Path}: amendments[{e.Index}] FY{e.Fy} matches no fiscal year (FY{string.Join(", FY", f.Years.Select(y => y.Fy))}); "
                    + "fix the amendment - only a manual fundamentals file (\"source\": \"manual\") can gain years");
        foreach (var e in d.Entries)
        {
            var yr = f.Years.FirstOrDefault(y => y.Fy == e.Fy);
            if (yr is null)
            {
                yr = new Year { Fy = e.Fy, AddedByAmendment = true };
                bool endAmended = d.Entries.Any(x => x.Fy == e.Fy && x.Field == "end"); // then the end comes from that entry
                if (!endAmended && int.TryParse(e.Fy, out var fyNum) && fyNum is > 1900 and < 2200)
                {
                    yr.End = new DateTime(fyNum, 12, 31);
                    f.Notes.Add($"FY{e.Fy}: added by amendment - 'end' assumed {fyNum}-12-31");
                }
                else if (!endAmended) f.Notes.Add($"year '{e.Fy}': added by amendment with no numeric fy - ordering and staleness cannot be checked");
                f.Years.Add(yr);
                f.Years = f.Years.OrderBy(y => y.End ?? DateTime.MinValue).ThenBy(y => y.Fy).ToList();
            }
            if (e.End is { } end)
            {
                f.Amendments.Add(new JsonObject { ["fy"] = e.Fy, ["field"] = e.Field, ["from"] = yr.End?.ToString("yyyy-MM-dd"), ["to"] = end.ToString("yyyy-MM-dd"), ["source"] = e.Source, ["date"] = e.Date });
                yr.End = end;
                f.Years = f.Years.OrderBy(y => y.End ?? DateTime.MinValue).ThenBy(y => y.Fy).ToList();
                continue;
            }
            f.Amendments.Add(new JsonObject { ["fy"] = e.Fy, ["field"] = e.Field, ["from"] = yr[e.Field], ["to"] = e.Value, ["source"] = e.Source, ["date"] = e.Date });
            yr[e.Field] = e.Value;
        }
    }

    public static string Warning(Fundamentals f) => f.Amendments.Count == 1 ? "1 amended value (not SEC data)" : $"{f.Amendments.Count} amended values (not SEC data)";
    public static JsonArray ToJson(Fundamentals f) => new(f.Amendments.Select(x => (JsonNode?)x.DeepClone()).ToArray());
}

static class J
{
    public static double? Num(JsonNode? n)
    {
        if (n is null) return null;
        if (n is JsonValue v)
        {
            if (v.TryGetValue<double>(out var d)) return double.IsFinite(d) ? d : null;
            if (v.TryGetValue<string>(out var s)) return ParseLoose(s);
        }
        return null;
    }

    // Accepts "1,234.5", "$12", "(5)" (accounting negative), "12%" (-> 0.12), "1.2e9". Returns null when unparseable.
    public static double? ParseLoose(string s)
    {
        s = s.Trim();
        if (s.Length == 0) return null;
        bool neg = s.StartsWith('(') && s.EndsWith(')');
        if (neg) s = s[1..^1];
        bool pct = s.EndsWith('%');
        s = s.Replace(",", "").Replace("$", "").Replace("%", "").Trim();
        if (!double.TryParse(s, NumberStyles.Float, CultureInfo.InvariantCulture, out var d) || !double.IsFinite(d)) return null;
        if (pct) d /= 100;
        return neg ? -d : d;
    }

    // True when a value is present (not null/empty) but does not parse as a number.
    public static bool Unparseable(JsonNode? n) => n is JsonValue v && v.TryGetValue<string>(out var s) && s.Trim().Length > 0 && ParseLoose(s) is null;

    public static bool? Bool(JsonNode? n, string field)
    {
        if (n is null) return null;
        if (n is JsonValue v && v.TryGetValue<bool>(out var b)) return b;
        if (n is JsonValue v2 && v2.TryGetValue<string>(out var s) && bool.TryParse(s, out b)) return b;
        throw new UsageException($"'{field}' must be true or false");
    }

    public static int? Int(JsonNode? n) => Num(n) is { } d ? (int)d : null;
    public static string? Str(JsonNode? n) => n is JsonValue v && v.TryGetValue<string>(out var s) ? s : n?.ToString();

    // Dates supplied by the caller are UTC: a "Z"/offset is converted to UTC and a bare date stays as written, so results
    // never depend on the machine's time zone.
    public static DateTime UtcDate(string s) => DateTime.Parse(s, CultureInfo.InvariantCulture, DateTimeStyles.AdjustToUniversal | DateTimeStyles.AssumeUniversal);

    public static JsonNode? LoadOpt(string? path) => path is null ? null : JsonNode.Parse(File.ReadAllText(path));

    // Alpaca MCP responses are often wrapped: {"_alpaca_mcp_security":..., "data": {...}}. Unwrap once.
    public static JsonNode? Unwrap(JsonNode? n) => n is JsonObject o && o["data"] is JsonObject d ? d : n;
}

static class Out
{
    static readonly JsonSerializerOptions Opts = new() { WriteIndented = true, PropertyNamingPolicy = JsonNamingPolicy.CamelCase, Encoder = System.Text.Encodings.Web.JavaScriptEncoder.UnsafeRelaxedJsonEscaping };
    public static void Write(object o) => Console.WriteLine(o is JsonNode jn ? jn.ToJsonString(Opts) : JsonSerializer.Serialize(o, Opts));
    public static double? R(double? x, int dp = 4) => x is { } v && double.IsFinite(v) ? Math.Round(v, dp) : null;
}

static class Stat
{
    public static double? Median(IEnumerable<double> xs)
    {
        var a = xs.OrderBy(x => x).ToArray();
        if (a.Length == 0) return null;
        return a.Length % 2 == 1 ? a[a.Length / 2] : (a[a.Length / 2 - 1] + a[a.Length / 2]) / 2;
    }

    public static double Mean(IReadOnlyList<double> xs) => xs.Count == 0 ? double.NaN : xs.Average();

    public static double StDev(IReadOnlyList<double> xs)
    {
        if (xs.Count < 2) return double.NaN;
        var m = xs.Average();
        return Math.Sqrt(xs.Sum(x => (x - m) * (x - m)) / (xs.Count - 1));
    }

    public static double? Cv(IReadOnlyList<double> xs)
    {
        if (xs.Count < 2) return null;
        var m = Mean(xs);
        return Math.Abs(m) < 1e-12 ? null : StDev(xs) / Math.Abs(m);
    }

    // Least-squares slope per period.
    public static double? Slope(IReadOnlyList<double> ys)
    {
        int n = ys.Count;
        if (n < 2) return null;
        double mx = (n - 1) / 2.0, my = ys.Average(), num = 0, den = 0;
        for (int i = 0; i < n; i++) { num += (i - mx) * (ys[i] - my); den += (i - mx) * (i - mx); }
        return num / den;
    }

    public static double? Cagr(double? first, double? last, double years)
        => first is > 0 && last is > 0 && years > 0 ? Math.Pow(last.Value / first.Value, 1 / years) - 1 : null;

    public static double Clamp(double x, double lo, double hi) => Math.Max(lo, Math.Min(hi, x));

    // Piecewise-linear map through (x,y) points, clamped at the ends. Points must be sorted by x.
    public static double Map(double x, params (double x, double y)[] pts)
    {
        if (x <= pts[0].x) return pts[0].y;
        for (int i = 1; i < pts.Length; i++)
            if (x <= pts[i].x)
                return pts[i - 1].y + (x - pts[i - 1].x) / (pts[i].x - pts[i - 1].x) * (pts[i].y - pts[i - 1].y);
        return pts[^1].y;
    }

    public static double? Bisect(Func<double, double> f, double lo, double hi, int iter = 200)
    {
        double flo = f(lo), fhi = f(hi);
        if (double.IsNaN(flo) || double.IsNaN(fhi) || Math.Sign(flo) == Math.Sign(fhi)) return null;
        for (int i = 0; i < iter; i++)
        {
            var mid = (lo + hi) / 2; var fm = f(mid);
            if (Math.Sign(fm) == Math.Sign(flo)) { lo = mid; flo = fm; } else hi = mid;
        }
        return (lo + hi) / 2;
    }
}

// ---------------------------------------------------------------------------------------------
// Core analytics shared by evaluate and screen
// ---------------------------------------------------------------------------------------------

sealed record YearMetrics(
    string Fy, double? Nroe, double? Payout, double? EquityPerShare, double? Roic, double? DebtToEquity,
    double? InterestCover, double? Fcf, double? GrossMargin, double? OperatingMargin, double? NormalisedEarnings);

/// <summary>Where the owner-earnings DCF starts. Value = cfo - |capex| - share-based pay (Sbc, null when unknown).</summary>
sealed record OwnerEarnings(string Period, DateTime? End, double Cfo, double Capex, double? Sbc, double Value);

static class Analytics
{
    public const int ReviewYears = 5; // McNiven's recommended review period.

    public static List<YearMetrics> PerYear(Fundamentals f, bool payoutIncludesBuybacks)
    {
        var res = new List<YearMetrics>();
        for (int i = 0; i < f.Years.Count; i++)
        {
            var y = f.Years[i];
            var prev = i > 0 ? f.Years[i - 1] : null;
            double? normNi = y[K.NetIncome] is { } ni ? ni - (y[K.UnusualItems] ?? 0) : null;
            double? avgEq = y[K.Equity] is { } eq ? (prev?[K.Equity] is { } pe ? (eq + pe) / 2 : eq) : null;
            double? nroe = normNi is { } nn && avgEq is > 0 ? nn / avgEq : null;

            double? dist = y[K.DividendsPaid] is { } div
                ? Math.Abs(div) + (payoutIncludesBuybacks ? Math.Max(0, Math.Abs(y[K.Buybacks] ?? 0) - Math.Abs(y[K.ShareIssuance] ?? 0)) : 0)
                : payoutIncludesBuybacks && y[K.Buybacks] is { } bb ? Math.Max(0, Math.Abs(bb) - Math.Abs(y[K.ShareIssuance] ?? 0)) : null;
            double? payout = dist is { } ds && normNi is > 0 ? Stat.Clamp(ds / normNi.Value, 0, 1) : null;

            double? eps = y[K.Equity] is { } e2 && y[K.SharesDiluted] is > 0 ? e2 / y[K.SharesDiluted] : null;
            double? investedCap = y[K.Equity] is { } e3 ? e3 + (y[K.TotalDebt] ?? 0) - (y[K.Cash] ?? 0) : null;
            double? roic = y[K.OperatingIncome] is { } ebit && investedCap is > 0 ? ebit * (1 - 0.21) / investedCap : null;
            double? de = y[K.TotalDebt] is { } td && y[K.Equity] is > 0 ? td / y[K.Equity] : null;
            double? ic = y[K.OperatingIncome] is { } ebit2 && y[K.InterestExpense] is > 0 ? ebit2 / y[K.InterestExpense] : null;
            double? fcf = y[K.Cfo] is { } cfo && y[K.Capex] is { } capex ? cfo - Math.Abs(capex) : null;
            double? gm = y[K.GrossProfit] is { } gp && y[K.Revenue] is > 0 ? gp / y[K.Revenue] : null;
            double? om = y[K.OperatingIncome] is { } oi && y[K.Revenue] is > 0 ? oi / y[K.Revenue] : null;
            res.Add(new YearMetrics(y.Fy, nroe, payout, eps, roic, de, ic, fcf, gm, om, normNi));
        }
        return res;
    }

    public static List<double> Last(IEnumerable<double?> xs, int n) => xs.Where(x => x.HasValue).Select(x => x!.Value).TakeLast(n).ToList();

    public static double? SharesForValuation(Fundamentals f) => f.SharesOutstanding is > 0 ? f.SharesOutstanding : f.Years.LastOrDefault()?[K.SharesDiluted];

    public const string SharesNote = "sharesOutstanding: "; // how every note about the share count starts, so screen can repeat it

    // What edgar noted about the share count; for a file without such a note (hand-filled, or fetched before valuekit
    // checked the count), a warning when the count is far from the latest year's diluted shares.
    public static List<string> ShareCountWarnings(Fundamentals f)
    {
        var noted = f.Notes.Where(x => x.StartsWith(SharesNote, StringComparison.Ordinal)).ToList();
        if (noted.Count > 0) return noted;
        if (f.SharesOutstanding is not > 0 || f.Years.LastOrDefault()?[K.SharesDiluted] is not { } d || d <= 0
            || f.SharesOutstanding.Value / d is >= 2 / 3.0 and <= 1.5) return [];
        return [$"{SharesNote}{f.SharesOutstanding} is {f.SharesOutstanding / d:F2} times the latest fiscal year's diluted shares ({d}). A split or share issue since then explains that; "
              + "otherwise the count is out of date or covers one share class, and every per-share value is wrong - check the latest filing or re-fetch"];
    }

    public const string Trailing = "trailing twelve months", FiscalYear = "fiscal year";

    // The latest twelve months of free cash flow less share-based pay: fiscal year + interim - the same months a year
    // earlier, or the latest fiscal year when there is no usable interim. Null when cfo or capex is missing.
    public static OwnerEarnings? LatestOwnerEarnings(Fundamentals f, List<string> warnings)
    {
        var ly = f.Years[^1];
        double? Fiscal(string k) => ly[k] is { } v ? (k == K.Cfo ? v : Math.Abs(v)) : null;
        double? Ttm(string k) => Fiscal(k) is { } y && f.Interim!.Current.GetValueOrDefault(k) is { } c && f.Interim.Prior.GetValueOrDefault(k) is { } p
            ? (k == K.Cfo ? y + c - p : y + Math.Abs(c) - Math.Abs(p)) : null;

        var (period, end, cfo, capex, sbc) = (FiscalYear, ly.End, Fiscal(K.Cfo), Fiscal(K.Capex), Fiscal(K.ShareBasedComp));
        if (f.Interim is { } it && ly.End is { } lyEnd && (it.End - lyEnd).TotalDays is > 0 and <= 300)
        {
            if (Ttm(K.Cfo) is { } tc && Ttm(K.Capex) is { } tx)
            {
                (period, end, cfo, capex) = (Trailing, it.End, tc, tx);
                if (Ttm(K.ShareBasedComp) is { } ts) sbc = ts;
                else if (sbc is not null) warnings.Add($"interim shareBasedCompensation incomplete: the FY{ly.Fy} figure is deducted from trailing free cash flow");
            }
            else warnings.Add($"interim cfo or capex incomplete: the owner-earnings DCF starts from FY{ly.Fy}");
        }
        if (cfo is null || capex is null)
        {
            warnings.Add("owner-earnings DCF not computed: cfo or capex missing for the latest fiscal year");
            return null;
        }
        if (sbc is null)
            warnings.Add("shareBasedCompensation missing: owner earnings are not reduced by share-based pay, which overstates them - "
                       + "re-fetch with `valuekit edgar` or fill it from the cash-flow statement");
        return new OwnerEarnings(period, end, cfo.Value, capex.Value, sbc, cfo.Value - capex.Value - (sbc ?? 0));
    }

    public const int ScopeMinYears = 3; // fiscal years with net income and equity, and own 10-K filings, that StockVal needs

    // StockVal's scope, shared by screen and evaluate. Any reason puts the company out-of-method (not rated, not valued).
    // Missing data fails, a loss does not: signs are the value gates' business.
    public static (List<string> reasons, string? warning) MethodScope(Fundamentals f)
    {
        var window = f.Years.TakeLast(ReviewYears).ToList();
        var reasons = new List<string>();
        var added = window.Count(y => y.AddedByAmendment);
        var reported = window.Count(y => !y.AddedByAmendment && y[K.NetIncome] is not null && y[K.Equity] is not null);
        if (reported < ScopeMinYears)
            reasons.Add($"track record: only {reported} of the last {window.Count} fiscal years report both net income and equity ({ScopeMinYears} required)"
                      + (added > 0 ? $"; {added} year(s) added by amendments do not count toward the {ScopeMinYears}-year track record" : ""));
        // Seasoning: a first 10-K carries comparative years, but they are one filing. Count distinct first-10-K accessions.
        var filings = window.Where(y => !string.IsNullOrEmpty(y.Accn)).Select(y => y.Accn).Distinct(StringComparer.Ordinal).Count();
        var missing = window.Where(y => string.IsNullOrEmpty(y.Accn) && !y.AddedByAmendment).Select(y => y.Fy).ToList();
        string? warning = null;
        if (filings < ScopeMinYears && missing.Count > 0)
            warning = $"seasoning not checked: 'accn' (accession of the first 10-K reporting the year) is missing for FY{string.Join(", FY", missing)} - "
                    + "re-fetch with `valuekit edgar` or fill it from the filings";
        else if (filings < ScopeMinYears && window.Count > 0)
            reasons.Add($"seasoning: the last {window.Count} fiscal years come from only {filings} of the company's own 10-K filings "
                      + $"({ScopeMinYears} required; comparative years in a first 10-K do not count)");
        return (reasons, warning);
    }

    // The shared ROIC-fallback trigger: the latest equity is reported but too thin for NROE - zero or negative, or for
    // non-financials 10% of assets or less (banks and insurers run on thin equity by design). Missing equity is not
    // "too small": too few years with equity is a method-scope question.
    public static bool RoicMode(Fundamentals f)
    {
        if (f.Years.LastOrDefault() is not { } ly || ly[K.Equity] is not { } eq) return false;
        if (eq <= 0) return true;
        return !f.IsFinancial && ly[K.TotalAssets] is > 0 and var ta && eq / ta <= 0.10;
    }

    public static double? EquityPerShare(Fundamentals f)
        => f.Years.LastOrDefault()?[K.Equity] is { } eq && SharesForValuation(f) is > 0 and var s ? eq / s : null;

    // McNiven StockVal: V = E * [((APC / RR) * RI) + D] / RR, where D = APC * payout (grossed up for franking), RI = APC - D.
    public static double StockVal(double equityPerShare, double apc, double rr, double payout, double grossUp = 1.0)
    {
        // APC <= 0 is floored to 0: the (APC / RR) * RI term would square a negative sign and turn losses into value.
        if (apc <= 0) return 0.0;
        var d = apc * payout;
        var ri = apc - d;
        return equityPerShare * ((apc / rr) * ri + d * grossUp) / rr;
    }

    // RR that makes StockVal equal to price (the "implied return" practitioners compare with their hurdle).
    public static (double? rr, string? note) ImpliedReturn(double e, double apc, double payout, double price, double grossUp)
    {
        if (e <= 0 || apc <= 0) return (null, "undefined: equity or APC not positive");
        double F(double rr) => StockVal(e, apc, rr, payout, grossUp) - price;
        if (F(0.005) < 0) return (null, "below 0.5%: price exceeds value at any sensible required return");
        if (F(1.0) > 0) return (null, "above 100%");
        return (Stat.Bisect(F, 0.005, 1.0), null);
    }

    // Owner-earnings DCF: FCF/share (after share-based pay) grows at g0, fading linearly to terminal growth over 10 years, discounted at rr.
    public static double? Dcf(double fcfPerShare, double g0, double rr, double terminal = 0.025)
    {
        if (fcfPerShare <= 0 || rr <= terminal + 0.005) return null;
        double pv = 0, cf = fcfPerShare;
        for (int t = 1; t <= 10; t++)
        {
            var g = g0 + (terminal - g0) * (t - 1) / 9.0;
            cf *= 1 + g;
            pv += cf / Math.Pow(1 + rr, t);
        }
        var tv = cf * (1 + terminal) / (rr - terminal);
        return pv + tv / Math.Pow(1 + rr, 10);
    }
}

static class Forensic
{
    public sealed record Piotroski(int? Score, int Tested, Dictionary<string, bool?> Signals);

    public static Piotroski F(Fundamentals f)
    {
        var sig = new Dictionary<string, bool?>
        {
            ["roaPositive"] = null, ["cfoPositive"] = null, ["roaImproving"] = null, ["accruals"] = null,
            ["leverageFalling"] = null, ["currentRatioRising"] = null, ["noDilution"] = null,
            ["grossMarginRising"] = null, ["assetTurnoverRising"] = null,
        };
        if (f.Years.Count < 2) return new(null, 0, sig);
        var t = f.Years[^1]; var p = f.Years[^2];
        static double? Div(double? a, double? b) => a is { } x && b is { } y && y != 0 ? x / y : null;
        static bool? Gt(double? a, double? b) => a is { } x && b is { } y ? x > y : null;

        // Piotroski (2000) scales by beginning-of-year assets; t-2 assets are used for the prior year when available.
        var pp = f.Years.Count >= 3 ? f.Years[^3] : null;
        var roaT = Div(t[K.NetIncome], p[K.TotalAssets]); var roaP = Div(p[K.NetIncome], pp?[K.TotalAssets] ?? p[K.TotalAssets]);
        sig["roaPositive"] = roaT is { } r ? r > 0 : null;
        sig["cfoPositive"] = t[K.Cfo] is { } c ? c > 0 : null;
        sig["roaImproving"] = Gt(roaT, roaP);
        sig["accruals"] = Gt(t[K.Cfo], t[K.NetIncome]);
        var levKey = t[K.LongTermDebt] is not null && p[K.LongTermDebt] is not null ? K.LongTermDebt : K.TotalDebt; // same field both years
        var levT = Div(t[levKey], t[K.TotalAssets]); var levP = Div(p[levKey], p[K.TotalAssets]);
        sig["leverageFalling"] = levT is { } lt && levP is { } lp ? lt <= lp : null;
        sig["currentRatioRising"] = Gt(Div(t[K.CurrentAssets], t[K.CurrentLiabilities]), Div(p[K.CurrentAssets], p[K.CurrentLiabilities]));
        sig["noDilution"] = t[K.SharesDiluted] is { } st && p[K.SharesDiluted] is { } sp ? st <= sp * 1.005 : null;
        sig["grossMarginRising"] = Gt(Div(t[K.GrossProfit], t[K.Revenue]), Div(p[K.GrossProfit], p[K.Revenue]));
        sig["assetTurnoverRising"] = Gt(Div(t[K.Revenue], p[K.TotalAssets]), Div(p[K.Revenue], pp?[K.TotalAssets] ?? p[K.TotalAssets]));

        var tested = sig.Values.Count(v => v.HasValue);
        if (tested < 6) return new(null, tested, sig);
        var passed = sig.Values.Count(v => v == true);
        return new((int)Math.Round(passed * 9.0 / tested), tested, sig);
    }

    // Original (1968) public-manufacturer Altman Z. Not meaningful for banks/insurers.
    public static (double? z, string zone, string? note) AltmanZ(Fundamentals f, double price)
    {
        if (f.IsFinancial) return (null, "n/a", "Altman Z not applied to financial companies");
        var y = f.Years.LastOrDefault();
        if (y is null) return (null, "n/a", "no data");
        var shares = Analytics.SharesForValuation(f);
        if (y[K.TotalAssets] is not > 0 || y[K.CurrentAssets] is null || y[K.CurrentLiabilities] is null ||
            y[K.RetainedEarnings] is null || y[K.OperatingIncome] is null || y[K.TotalLiabilities] is not > 0 ||
            y[K.Revenue] is null || shares is null)
            return (null, "n/a", "insufficient balance-sheet data for Altman Z");
        double ta = y[K.TotalAssets]!.Value;
        var z = 1.2 * (y[K.CurrentAssets]!.Value - y[K.CurrentLiabilities]!.Value) / ta
              + 1.4 * y[K.RetainedEarnings]!.Value / ta
              + 3.3 * y[K.OperatingIncome]!.Value / ta
              + 0.6 * price * shares.Value / y[K.TotalLiabilities]!.Value
              + 1.0 * y[K.Revenue]!.Value / ta;
        return (z, z > 2.99 ? "safe" : z >= 1.81 ? "grey" : "distress", null);
    }

    // Beneish (1999) eight-variable M-score.
    public static (double? m, Dictionary<string, double?> parts, string? note) BeneishM(Fundamentals f)
    {
        var parts = new Dictionary<string, double?>();
        if (f.Years.Count < 2) return (null, parts, "needs two years");
        var t = f.Years[^1]; var p = f.Years[^2];
        static double? D(double? a, double? b) => a is { } x && b is { } y && y != 0 ? x / y : null;
        static double? Ratio(double? a, double? b) => a is { } x && b is { } y && y != 0 ? x / y : null;

        parts["DSRI"] = Ratio(D(t[K.Receivables], t[K.Revenue]), D(p[K.Receivables], p[K.Revenue]));
        var gmT = D(t[K.GrossProfit], t[K.Revenue]); var gmP = D(p[K.GrossProfit], p[K.Revenue]);
        parts["GMI"] = Ratio(gmP, gmT);
        double? Aq(Year y) => y[K.TotalAssets] is > 0 && y[K.CurrentAssets] is { } ca && y[K.Ppe] is { } ppe ? 1 - (ca + ppe) / y[K.TotalAssets]!.Value : null;
        parts["AQI"] = Ratio(Aq(t), Aq(p));
        parts["SGI"] = D(t[K.Revenue], p[K.Revenue]);
        double? Dep(Year y) => y[K.Depreciation] is { } d && y[K.Ppe] is { } ppe && d + ppe != 0 ? d / (d + ppe) : null;
        parts["DEPI"] = Ratio(Dep(p), Dep(t));
        parts["SGAI"] = Ratio(D(t[K.Sga], t[K.Revenue]), D(p[K.Sga], p[K.Revenue]));
        double? Lv(Year y) => y[K.TotalAssets] is > 0 && y[K.CurrentLiabilities] is { } cl ? (cl + (y[K.LongTermDebt] ?? 0)) / y[K.TotalAssets]!.Value : null;
        parts["LVGI"] = Ratio(Lv(t), Lv(p));
        parts["TATA"] = t[K.NetIncome] is { } ni && t[K.Cfo] is { } cfo && t[K.TotalAssets] is > 0 ? (ni - cfo) / t[K.TotalAssets]!.Value : null;

        // Neutral value (1.0, or 0 for TATA) substitutes for a missing index, but at most two may be missing.
        var missing = parts.Where(kv => kv.Value is null).Select(kv => kv.Key).ToList();
        if (missing.Count > 2) return (null, parts, $"too many missing inputs: {string.Join(",", missing)}");
        double G(string k, double neutral) => parts[k] ?? neutral;
        var m = -4.84 + 0.920 * G("DSRI", 1) + 0.528 * G("GMI", 1) + 0.404 * G("AQI", 1) + 0.892 * G("SGI", 1)
              + 0.115 * G("DEPI", 1) - 0.172 * G("SGAI", 1) + 4.679 * G("TATA", 0) - 0.327 * G("LVGI", 1);
        return (m, parts, missing.Count > 0 ? $"neutral values substituted for: {string.Join(",", missing)}" : null);
    }
}

static class Prices
{
    // Accepts: [1,2,3] | [{"t":..,"c":..}] | {"bars":{"SYM":[...]}} | {"symbol":"SYM","bars":[...]} | {"data":{...}} | {"SYM":[...]} | [doc, doc]
    public static Dictionary<string, List<(DateTime t, double c)>> Bars(params JsonNode?[] docs)
    {
        var res = new Dictionary<string, List<(DateTime, double)>>(StringComparer.OrdinalIgnoreCase);
        void AddSeries(string sym, JsonArray arr)
        {
            if (!res.TryGetValue(sym, out var list)) res[sym] = list = [];
            int i = 0;
            foreach (var b in arr)
            {
                i++;
                if (b is JsonObject o && J.Num(o["c"] ?? o["close"]) is { } c)
                {
                    var t = J.Str(o["t"] ?? o["timestamp"]) is { } ts && DateTime.TryParse(ts, CultureInfo.InvariantCulture, DateTimeStyles.AdjustToUniversal, out var d) ? d : DateTime.MinValue.AddDays(i);
                    list.Add((t.Date, c));
                }
                else if (J.Num(b) is { } v) list.Add((DateTime.MinValue.AddDays(i), v));
            }
        }
        void Walk(JsonNode? n)
        {
            n = J.Unwrap(n);
            if (n is JsonArray docArr)
            {
                // A bare array of bars (or closes) is one unnamed series; otherwise it is a list of documents.
                if (docArr.Count > 0 && (docArr[0] is JsonObject b0 && (b0["c"] ?? b0["close"]) is not null || J.Num(docArr[0]) is not null)) AddSeries("_", docArr);
                else foreach (var d in docArr) Walk(d);
                return;
            }
            if (n is not JsonObject o) return;
            if (o["bars"] is JsonObject bars) { foreach (var kv in bars) if (kv.Value is JsonArray a) AddSeries(kv.Key, a); return; }
            if (o["bars"] is JsonArray single) { AddSeries(J.Str(o["symbol"]) ?? "_", single); return; } // single-symbol endpoint
            foreach (var kv in o) if (kv.Value is JsonArray a) AddSeries(kv.Key, a);
        }
        foreach (var d in docs) Walk(d);
        foreach (var k in res.Keys.ToList())
            res[k] = res[k].GroupBy(x => x.Item1).Select(g => g.Last()).OrderBy(x => x.Item1).ToList();
        return res;
    }

    // Closes plus bars-per-year inferred from timestamp spacing (52 when there are no timestamps).
    public static (List<double> closes, double periodsPerYear, string? problem) Series(JsonNode? n, string? symbol = null)
    {
        if (n is JsonArray arr && arr.All(x => J.Num(x) is not null)) return (arr.Select(x => J.Num(x)!.Value).ToList(), 52, null);
        var bars = Bars(n);
        if (bars.Count == 0) return ([], 52, n is null ? null : "price history supplied but no bars could be read");
        List<(DateTime t, double c)> s;
        if (symbol is not null && bars.TryGetValue(symbol, out var mine)) s = mine;
        else if (bars.Count == 1) s = bars.First().Value;
        else return ([], 52, $"price history holds {bars.Count} symbols ({string.Join(",", bars.Keys.Take(5))}) and none is {symbol} - ignored");
        var gaps = s.Zip(s.Skip(1), (a, b) => (b.t - a.t).TotalDays).Where(d => d > 0 && s[0].t.Year > 1900).ToList();
        var ppy = gaps.Count > 0 ? Math.Round(365.25 / Stat.Median(gaps)!.Value) : 52;
        return (s.Select(x => x.c).ToList(), ppy is >= 200 ? 252 : ppy, null);
    }

    public static double? MaxDrawdown(IReadOnlyList<double> closes)
    {
        if (closes.Count < 2) return null;
        double peak = closes[0], mdd = 0;
        foreach (var c in closes) { peak = Math.Max(peak, c); mdd = Math.Max(mdd, 1 - c / peak); }
        return mdd;
    }

    public static double? AnnualVol(IReadOnlyList<double> closes, double periodsPerYear = 52)
    {
        if (closes.Count < 10) return null;
        var r = new List<double>();
        for (int i = 1; i < closes.Count; i++) if (closes[i - 1] > 0 && closes[i] > 0) r.Add(Math.Log(closes[i] / closes[i - 1]));
        return Stat.StDev(r) * Math.Sqrt(periodsPerYear);
    }

    // Latest price per symbol from an Alpaca snapshot / latest-trade response or a plain {"SYM": price} map.
    public static Dictionary<string, double> Latest(JsonNode? n)
    {
        var res = new Dictionary<string, double>(StringComparer.OrdinalIgnoreCase);
        void Walk(JsonNode? node)
        {
            node = J.Unwrap(node);
            if (node is JsonArray a) { foreach (var x in a) Walk(x); return; }
            if (node is not JsonObject o) return;
            if (o["snapshots"] is JsonObject s) { Walk(s); return; }
            if (o["trades"] is JsonObject tr) { Walk(tr); return; }
            foreach (var kv in o)
            {
                if (J.Num(kv.Value) is { } p) { res[kv.Key] = p; continue; }
                if (kv.Value is JsonObject so)
                {
                    var price = J.Num(so["latestTrade"]?["p"]) ?? J.Num(so["p"]) ?? J.Num(so["dailyBar"]?["c"]) ?? J.Num(so["prevDailyBar"]?["c"]);
                    if (price is { } pp) res[kv.Key] = pp;
                }
            }
        }
        Walk(n);
        return res;
    }
}

// ---------------------------------------------------------------------------------------------
// edgar: SEC companyfacts -> fundamentals.json
// ---------------------------------------------------------------------------------------------

static class Edgar
{
    // Ordered tag fallbacks. The first tag with a value for a given fiscal year wins (tags change across years).
    public static readonly Dictionary<string, string[]> Flow = new()
    {
        [K.Revenue] = ["Revenues", "RevenueFromContractWithCustomerExcludingAssessedTax", "RevenueFromContractWithCustomerIncludingAssessedTax", "SalesRevenueNet", "SalesRevenueGoodsNet"],
        ["costOfRevenue"] = ["CostOfRevenue", "CostOfGoodsAndServicesSold", "CostOfGoodsSold"],
        ["pretaxIncome"] = ["IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest", "IncomeLossFromContinuingOperationsBeforeIncomeTaxesMinorityInterestAndIncomeLossFromEquityMethodInvestments"],
        [K.GrossProfit] = ["GrossProfit"],
        [K.OperatingIncome] = ["OperatingIncomeLoss"],
        [K.NetIncome] = ["NetIncomeLoss", "NetIncomeLossAvailableToCommonStockholdersBasic", "ProfitLoss"],
        [K.DividendsPaid] = ["PaymentsOfDividends", "PaymentsOfDividendsCommonStock", "PaymentsOfOrdinaryDividends"],
        [K.Buybacks] = ["PaymentsForRepurchaseOfCommonStock"],
        [K.ShareIssuance] = ["ProceedsFromIssuanceOfCommonStock", "ProceedsFromStockOptionsExercised"],
        [K.InterestExpense] = ["InterestExpense", "InterestExpenseNonoperating", "InterestExpenseDebt"],
        [K.Cfo] = ["NetCashProvidedByUsedInOperatingActivities", "NetCashProvidedByUsedInOperatingActivitiesContinuingOperations"],
        [K.Capex] = ["PaymentsToAcquirePropertyPlantAndEquipment", "PaymentsToAcquireProductiveAssets"],
        [K.ShareBasedComp] = ["ShareBasedCompensation", "AllocatedShareBasedCompensationExpense"],
        [K.Depreciation] = ["DepreciationDepletionAndAmortization", "DepreciationAndAmortization", "DepreciationAmortizationAndAccretionNet", "Depreciation"],
        [K.Sga] = ["SellingGeneralAndAdministrativeExpense"],
        [K.SharesDiluted] = ["WeightedAverageNumberOfDilutedSharesOutstanding", "WeightedAverageNumberOfSharesOutstandingBasic"],
    };

    public static readonly Dictionary<string, string[]> Instant = new()
    {
        [K.TotalAssets] = ["Assets"],
        [K.CurrentAssets] = ["AssetsCurrent"],
        [K.CurrentLiabilities] = ["LiabilitiesCurrent"],
        [K.TotalLiabilities] = ["Liabilities"],
        [K.Equity] = ["StockholdersEquity", "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest"],
        ["equityInclNci"] = ["StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest", "StockholdersEquity"],
        [K.RetainedEarnings] = ["RetainedEarningsAccumulatedDeficit"],
        [K.Cash] = ["CashAndCashEquivalentsAtCarryingValue", "CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents", "Cash"],
        [K.Receivables] = ["AccountsReceivableNetCurrent", "ReceivablesNetCurrent"],
        [K.Ppe] = ["PropertyPlantAndEquipmentNet", "PropertyPlantAndEquipmentAndFinanceLeaseRightOfUseAssetAfterAccumulatedDepreciationAndAmortization"],
        ["ltdNoncurrent"] = ["LongTermDebtNoncurrent", "LongTermDebtAndCapitalLeaseObligations"],
        ["ltdTotal"] = ["LongTermDebt", "DebtInstrumentCarryingAmount"],
        ["ltdCurrent"] = ["LongTermDebtCurrent"],
        ["debtCurrent"] = ["DebtCurrent"], // by definition already includes short-term borrowings / commercial paper
        ["shortTerm"] = ["ShortTermBorrowings", "CommercialPaper"],
    };

    public sealed record Fact(DateTime? Start, DateTime End, double Val, string Form, DateTime Filed, string? Accn, string? Tag = null);

    const double CoverMinRatio = 0.8, CoverMaxRatio = 1.25; // cover count / diluted shares: outside this the two disagree

    public enum ShareSource { None, Cover, Diluted }

    /// <summary>Which share count to value on: the cover-page count, or diluted weighted-average shares when the cover count is
    /// missing, out of date or far below them. Companies with several share classes report the cover count per class, and
    /// companyfacts leaves out per-class values, so what is left can be years old or one class only.
    /// Floor is the oldest date either may have (the latest fiscal year end).</summary>
    public static (ShareSource source, string? note) PickShareCount((double val, DateTime end)? cover, Fact? diluted, DateTime? floor)
    {
        bool Old(DateTime end) => floor is { } fl && (fl - end).TotalDays > 10;
        var had = cover is { } h ? $"{h.val} as of {h.end:yyyy-MM-dd}" : "";
        if (cover is { } c0 && (Old(c0.end) || c0.val <= 0)) cover = null;
        if (diluted is not null && Old(diluted.End)) diluted = null;
        if (diluted is null)
            return cover is not null ? (ShareSource.Cover, null)
                : (ShareSource.None, $"{Analytics.SharesNote}no current share count in SEC companyfacts ({(had.Length > 0 ? "the last cover-page count is " + had : "no cover-page count, no diluted shares")}) - left empty, and nothing per share can be computed. Take the "
                                   + "count from the latest filing and record it as a sharesDiluted amendment for the latest fiscal year.");
        var used = $"{diluted.Val} for {diluted.Start:yyyy-MM-dd} to {diluted.End:yyyy-MM-dd} ({diluted.Form} filed {diluted.Filed:yyyy-MM-dd})";
        if (cover is not { } c || (diluted.End - c.end).TotalDays > 10)
            return (ShareSource.Diluted, Analytics.SharesNote
                + (had.Length > 0 ? $"the last cover-page count ({had}) is older than the latest reported period" : "there is no cover-page count for the company as a whole")
                + $", so diluted weighted-average shares are used instead: {used}. Companies with several share classes report cover counts per class, which SEC companyfacts leaves out.");
        var ratio = c.val / diluted.Val;
        if (ratio < CoverMinRatio)
            return (ShareSource.Diluted, $"{Analytics.SharesNote}the cover-page count ({had}) is only {ratio:P0} of diluted weighted-average shares, so it probably covers one share "
                + $"class: the diluted figure is used instead: {used}. After a reverse split or a large buyback the cover count is the right one - check the filing.");
        if (ratio > CoverMaxRatio)
            return (ShareSource.Cover, $"{Analytics.SharesNote}the cover-page count ({had}) is {ratio:F1} times diluted weighted-average shares ({used}) and is kept: a split, share issue "
                + "or conversion since then explains that, but check the filing.");
        return (ShareSource.Cover, null);
    }

    /// <summary>The newest weighted-average share count: latest period end, then the earlier tag (diluted before basic), then the
    /// shortest period (a quarter is more current than nine months), then the latest filing. byTag: facts per tag, in order.</summary>
    public static Fact? LatestDiluted(IEnumerable<IEnumerable<Fact>> byTag) => byTag
        .SelectMany((facts, i) => facts.Where(f => f.Start is not null && f.Val > 0).Select(f => (i, f)))
        .OrderByDescending(x => x.f.End).ThenBy(x => x.i).ThenBy(x => x.f.End - x.f.Start!.Value).ThenByDescending(x => x.f.Filed)
        .Select(x => x.f).FirstOrDefault();

    public static async Task Run(Args a)
    {
        var tickers = Kit.Tickers(a, "edgar");
        var ua = Kit.SecUserAgent(a).value
            ?? throw new UsageException("SEC requires a descriptive User-Agent with contact details: pass --user-agent \"Your Name your@email\", set SEC_USER_AGENT, or run `valuekit config --sec-user-agent \"Your Name your@email\"` once");
        var years = a.Int("years", 10);
        var outDir = a.Str("out-dir");
        // With --out-dir, a manual file there is kept (as by fetch) unless --replace-manual.
        var kept = outDir is null || a.Str("replace-manual") == "true" ? []
            : tickers.Where(t => Fetch.IsManual(Path.Combine(outDir, $"{t}.fundamentals.json"))).ToList();
        var todo = tickers.Except(kept).ToList();
        var fetched = todo.Count > 0 ? await FetchMany(todo, ua, years, outDir) : [];
        if (kept.Count > 0)
        {
            var results = new JsonArray(tickers.Select(t => (JsonNode?)(kept.Contains(t) ? Fetch.KeptManual(t, Path.Combine(outDir!, $"{t}.fundamentals.json"))
                : fetched.First(r => r!["ticker"]!.ToString() == t)!.DeepClone())).ToArray());
            Out.Write(results);
        }
        else Out.Write(fetched.Count == 1 && outDir is null ? fetched[0]! : fetched);
    }

    /// <summary>Fetches each ticker from SEC EDGAR. With outDir, writes files and returns per-ticker summaries; otherwise returns the fundamentals.</summary>
    public static async Task<JsonArray> FetchMany(IReadOnlyList<string> tickers, string ua, int years, string? outDir)
    {
        using var http = Client(ua);
        var cikByTicker = await CikMap(http);

        var results = new JsonArray();
        foreach (var ticker in tickers)
        {
            var key = ticker.Replace('.', '-');
            if (!cikByTicker.TryGetValue(key, out var ct))
            {
                results.Add(new JsonObject { ["ticker"] = ticker, ["status"] = "error", ["reason"] = NotFound });
                continue;
            }
            try
            {
                var f = await Build(http, ticker, ct.cik, ct.title, years);
                var json = f.ToJson();
                if (outDir is not null)
                {
                    Directory.CreateDirectory(outDir);
                    var path = Path.Combine(outDir, $"{ticker}.fundamentals.json");
                    File.WriteAllText(path, json.ToJsonString(Kit.FileJson));
                    results.Add(new JsonObject { ["ticker"] = ticker, ["status"] = "ok", ["source"] = "edgar", ["file"] = path, ["fetchedAt"] = f.FetchedAt, ["years"] = f.Years.Count, ["notes"] = new JsonArray(f.Notes.Select(n => (JsonNode?)n).ToArray()) });
                }
                else results.Add(json);
            }
            catch (Exception ex) when (ex is not UsageException)
            {
                results.Add(new JsonObject { ["ticker"] = ticker, ["status"] = "error", ["reason"] = ex.Message });
            }
        }
        return results;
    }

    public const string NotFound = "ticker not found in SEC company_tickers.json (foreign filer, ETF or delisted?)";

    public static HttpClient Client(string ua)
    {
        var http = new HttpClient();
        http.DefaultRequestHeaders.TryAddWithoutValidation("User-Agent", ua);
        http.DefaultRequestHeaders.Accept.Add(new MediaTypeWithQualityHeaderValue("application/json"));
        return http;
    }

    /// <summary>SEC's ticker map (dots written as dashes): ticker -> (10-digit CIK, company title).</summary>
    public static async Task<Dictionary<string, (string cik, string title)>> CikMap(HttpClient http)
    {
        var map = await GetJson(http, $"{Kit.SecWww}/files/company_tickers.json", TimeSpan.FromDays(7));
        var cikByTicker = new Dictionary<string, (string cik, string title)>(StringComparer.OrdinalIgnoreCase);
        foreach (var kv in map!.AsObject())
        {
            var t = kv.Value!["ticker"]!.ToString().Replace('.', '-');
            cikByTicker[t] = (((long)J.Num(kv.Value["cik_str"])!.Value).ToString("D10"), kv.Value["title"]!.ToString());
        }
        return cikByTicker;
    }

    public static async Task<Fundamentals> Build(HttpClient http, string ticker, string cik, string title, int years)
    {
        var (facts, factsAt) = await GetJsonAt(http, $"{Kit.SecData}/api/xbrl/companyfacts/CIK{cik}.json", TimeSpan.FromHours(12));
        var subs = await GetJson(http, $"{Kit.SecData}/submissions/CIK{cik}.json", TimeSpan.FromHours(12));
        var gaap = facts?["facts"]?["us-gaap"] as JsonObject
            ?? throw new InvalidOperationException("no us-gaap facts (IFRS/foreign filer?) - use the web-research fallback");

        List<Fact> Series(string tag, string unit = "USD")
        {
            var arr = gaap[tag]?["units"]?[unit] as JsonArray;
            if (arr is null) return [];
            var list = new List<Fact>();
            foreach (var x in arr)
            {
                if (x is null) continue;
                var form = x["form"]?.ToString() ?? "";
                if (!form.StartsWith("10-K") && !form.StartsWith("10-Q") && !form.StartsWith("8-K")) continue;
                DateTime? start = x["start"] is { } s ? DateTime.Parse(s.ToString(), CultureInfo.InvariantCulture) : null;
                if (J.Num(x["val"]) is not { } val) continue;
                list.Add(new Fact(start, DateTime.Parse(x["end"]!.ToString(), CultureInfo.InvariantCulture),
                    val, form, DateTime.Parse(x["filed"]!.ToString(), CultureInfo.InvariantCulture), x["accn"]?.ToString()));
            }
            return list;
        }
        static bool Annual(Fact f) => f.Start is { } s && (f.End - s).TotalDays is >= 330 and <= 400;

        // Fiscal year ends = period ends of annual net income reported on 10-K forms.
        var ends = Flow[K.NetIncome].SelectMany(t => Series(t)).Where(f => Annual(f) && f.Form.StartsWith("10-K"))
            .Select(f => f.End).Distinct().OrderBy(d => d).ToList();
        // Ends less than ~300 days after the previous fiscal-year end belong to that year (52/53-week years drift by days; FY changes give short years).
        var fyEnds = new List<DateTime>();
        foreach (var e in ends) if (fyEnds.Count == 0 || (e - fyEnds[^1]).TotalDays > 300) fyEnds.Add(e); else fyEnds[^1] = e;
        DateTime? priorEnd = fyEnds.Count > 1 ? fyEnds[^2] : null; // the fiscal year before the latest one
        fyEnds = fyEnds.TakeLast(years).ToList();
        if (fyEnds.Count == 0) throw new InvalidOperationException("no annual 10-K net income facts found");

        var fallbacks = new SortedDictionary<string, SortedSet<string>>(); // "key<-Tag" -> fiscal year labels
        var labelOf = new Dictionary<DateTime, string>(); // fiscal year end -> its label, so notes name the year as "fy" does
        void Note(string what, DateTime end) { if (!fallbacks.TryGetValue(what, out var set)) fallbacks[what] = set = []; set.Add(labelOf[end]); }

        double? Pick(IReadOnlyList<string> tags, DateTime end, bool flow, string unit = "USD", string? key = null)
        {
            for (int i = 0; i < tags.Count; i++)
            {
                var match = Series(tags[i], unit).Where(f => Math.Abs((f.End - end).TotalDays) <= 10 && (!flow || Annual(f)))
                    .OrderByDescending(f => f.Filed).FirstOrDefault();
                if (match is null) continue;
                if (i > 0 && key is not null) Note($"{key}<-{tags[i]}", end);
                return match.Val;
            }
            return null;
        }

        var fund = new Fundamentals
        {
            Ticker = ticker, Name = title, Cik = cik, Source = $"SEC EDGAR companyfacts CIK{cik}",
            FetchedAt = factsAt.ToString("yyyy-MM-ddTHH:mm:ssZ"), // when SEC served the data (cache write time if cached)
            Sic = J.Int(subs?["sic"]), SicDescription = subs?["sicDescription"]?.ToString(),
        };
        fund.IsFinancial = fund.Sic is >= 6000 and < 6800;

        // The accession of the earliest-filed 10-K reporting annual net income for this year end: an IPO's first 10-K
        // carries every comparative year, so its years share one accession (the seasoning rule counts distinct ones).
        string? First10KAccn(DateTime end) => Flow[K.NetIncome].SelectMany(t => Series(t))
            .Where(f => f.Form.StartsWith("10-K") && Annual(f) && Math.Abs((f.End - end).TotalDays) <= 10)
            .OrderBy(f => f.Filed).FirstOrDefault()?.Accn;

        foreach (var end in fyEnds)
        {
            var label = (end.Month == 1 && end.Day <= 7 ? end.Year - 1 : end.Year).ToString(CultureInfo.InvariantCulture);
            if (fund.Years.Any(x => x.Fy == label)) label = end.ToString("yyyy-MM");
            labelOf[end] = label;
            var y = new Year { Fy = label, End = end, Accn = First10KAccn(end) };
            foreach (var (k, tags) in Flow) if (k is not ("costOfRevenue" or "pretaxIncome")) y[k] = Pick(tags, end, true, k == K.SharesDiluted ? "shares" : "USD", key: k);
            foreach (var (k, tags) in Instant) if (k is not ("ltdNoncurrent" or "ltdTotal" or "ltdCurrent" or "debtCurrent" or "shortTerm" or "equityInclNci")) y[k] = Pick(tags, end, false, key: k);
            bool hadGp = y[K.GrossProfit] is not null, hadOi = y[K.OperatingIncome] is not null, hadTl = y[K.TotalLiabilities] is not null;
            y[K.GrossProfit] ??= y[K.Revenue] is { } rev && Pick(Flow["costOfRevenue"], end, true) is { } cost ? rev - cost : null;
            // EBIT proxy when no operating-income line is tagged: pre-tax income + interest expense.
            y[K.OperatingIncome] ??= Pick(Flow["pretaxIncome"], end, true) is { } pti ? pti + (y[K.InterestExpense] ?? 0) : null;
            if (y[K.TotalLiabilities] is null && y[K.TotalAssets] is { } ta && Pick(Instant["equityInclNci"], end, false) is { } eqAll)
                y[K.TotalLiabilities] = ta - eqAll;
            if (!hadGp && y[K.GrossProfit] is not null) Note("grossProfit<-revenue minus cost of revenue", end);
            if (!hadOi && y[K.OperatingIncome] is not null) Note("operatingIncome<-pre-tax income plus interest (EBIT proxy)", end);
            if (!hadTl && y[K.TotalLiabilities] is not null) Note("totalLiabilities<-assets minus total equity", end);
            var ltdNc = Pick(Instant["ltdNoncurrent"], end, false);
            var ltdCur = Pick(Instant["ltdCurrent"], end, false);
            var st = Pick(Instant["shortTerm"], end, false);
            if (ltdCur is null && Pick(Instant["debtCurrent"], end, false) is { } dc) { ltdCur = dc; st = null; } // DebtCurrent already includes short-term debt
            var ltdTot = Pick(Instant["ltdTotal"], end, false);
            y[K.LongTermDebt] = ltdNc ?? ltdTot;
            y[K.TotalDebt] = ltdNc is { } nc ? nc + (ltdCur ?? 0) + (st ?? 0)
                           : ltdTot is { } tot ? tot + (st ?? 0)
                           : ltdCur is { } c2 ? c2 + (st ?? 0) : st;
            y[K.UnusualItems] = null;
            fund.Years.Add(y);
        }

        // The longest period of `tag` that starts right after fiscal year end `after` and is shorter than a year,
        // optionally ending on a given date.
        Fact? YearToDate(string tag, DateTime after, DateTime? end = null) => Series(tag)
            .Where(f => f.Start is { } s && Math.Abs((s - after).TotalDays - 1) <= 10 && !Annual(f) && (end is not { } e || Math.Abs((f.End - e).TotalDays) <= 10))
            .OrderByDescending(f => f.End).ThenByDescending(f => f.Filed).FirstOrDefault();

        // The cash-flow lines of the newest 10-Q after the latest fiscal year, with the same months a year earlier. Each
        // line uses the tag its fiscal-year figure came from, so the three parts are comparable.
        Interim? BuildInterim()
        {
            var lastEnd = fyEnds[^1];
            if (priorEnd is not { } prevEnd || (lastEnd - prevEnd).TotalDays is < 330 or > 400) return null; // a changed fiscal year: the months do not line up
            Interim? it = null;
            foreach (var k in K.InterimKeys)
            {
                var tag = Flow[k].FirstOrDefault(t => Series(t).Any(x => Annual(x) && Math.Abs((x.End - lastEnd).TotalDays) <= 10));
                var cur = tag is null ? null : YearToDate(tag, lastEnd, it?.End);
                if (it is null)
                {
                    if (cur is null) return null; // operating cash flow comes first: without it there is no interim
                    it = new Interim { Start = cur.Start, End = cur.End };
                }
                it.Current[k] = cur?.Val;
                it.Prior[k] = cur is null ? null : YearToDate(tag!, prevEnd, cur.End.AddYears(-1))?.Val;
            }
            return it;
        }
        fund.Interim = BuildInterim();

        // Shares outstanding from the cover page (dei), checked against diluted shares. Several classes on the same filing are summed.
        (double val, DateTime end)? cover = null;
        if (facts?["facts"]?["dei"]?["EntityCommonStockSharesOutstanding"]?["units"]?["shares"] is JsonArray so && so.Count > 0)
        {
            var latest = so.Where(x => x is not null).GroupBy(x => x!["accn"]!.ToString())
                .Select(g => (filed: g.Max(x => x!["filed"]!.ToString()), top: g.GroupBy(x => x!["end"]!.ToString()).OrderByDescending(e => e.Key).First()))
                .OrderByDescending(x => x.filed).First();
            cover = (latest.top.Sum(x => J.Num(x!["val"]) ?? 0), DateTime.Parse(latest.top.Key, CultureInfo.InvariantCulture));
        }
        var diluted = LatestDiluted(Flow[K.SharesDiluted].Select(t => Series(t, "shares")));
        var (shareSource, sharesNote) = PickShareCount(cover, diluted, fyEnds[^1]);
        fund.SharesOutstanding = shareSource switch { ShareSource.Cover => cover!.Value.val, ShareSource.Diluted => diluted!.Val, _ => null };
        if (sharesNote is not null) fund.Notes.Add(sharesNote);

        foreach (var (what, fys) in fallbacks)
            fund.Notes.Add($"fallback XBRL concept used: {what} (FY{string.Join(", FY", fys)}) - check comparability, e.g. basic vs diluted shares or equity incl. non-controlling interest");
        fund.Notes.Add("unusualItems is not available from XBRL: review the 10-K (or news) and set after-tax unusual gains (+) / losses (-) per year before trusting NROE.");
        fund.Notes.Add("totalDebt excludes operating-lease liabilities.");
        if (fund.IsFinancial) fund.Notes.Add($"SIC {fund.Sic} is a financial company: Altman Z, gross margin and debt/FCF tests are not meaningful.");
        var missing = K.Core.Where(k => fund.Years.TakeLast(5).Any(y => y[k] is null)).ToList();
        if (missing.Count > 0) fund.Notes.Add($"missing in at least one of the last 5 years: {string.Join(", ", missing)} - fill from the filing or a secondary source if material.");
        return fund;
    }

    public static async Task<JsonNode?> GetJson(HttpClient http, string url, TimeSpan maxAge) => (await GetJsonAt(http, url, maxAge)).node;

    public static async Task<(JsonNode? node, DateTime fetchedAt)> GetJsonAt(HttpClient http, string url, TimeSpan maxAge)
    {
        var cacheDir = Environment.GetEnvironmentVariable("VALUEKIT_CACHE_DIR") is { Length: > 0 } cd ? cd
            : Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.UserProfile), ".cache", "valuekit", "edgar");
        Directory.CreateDirectory(cacheDir);
        var cache = Path.Combine(cacheDir, Convert.ToHexString(System.Security.Cryptography.SHA1.HashData(System.Text.Encoding.UTF8.GetBytes(url))) + ".json");
        if (File.Exists(cache) && DateTime.UtcNow - File.GetLastWriteTimeUtc(cache) < maxAge)
        {
            try { return (JsonNode.Parse(await File.ReadAllTextAsync(cache)), File.GetLastWriteTimeUtc(cache)); }
            catch (JsonException)
            {
                try { File.Delete(cache); } // corrupt cache entry: refetch
                catch (Exception ex) when (ex is FileNotFoundException or DirectoryNotFoundException) { } // another run removed it first
            }
        }
        for (int attempt = 0; ; attempt++)
        {
            await Task.Delay(120); // stay well under SEC's 10 requests/second
            using var resp = await http.GetAsync(url);
            if (((int)resp.StatusCode == 429 || (int)resp.StatusCode >= 500) && attempt < 3) { await Kit.RetryDelay(1.0 * (attempt + 1)); continue; }
            if ((int)resp.StatusCode == 403) throw new HttpRequestException("SEC returned 403: the User-Agent lacks real contact details, or SEC is throttling or blocking this network (common for cloud and sandbox IPs) - retry later, or build a manual fundamentals file from the filings");
            if (!resp.IsSuccessStatusCode) throw new HttpRequestException($"SEC returned HTTP {(int)resp.StatusCode} for {url}");
            var body = await resp.Content.ReadAsStringAsync();
            var node = JsonNode.Parse(body); // validate before caching
            // Write a private temp file, then swap it in: a concurrent reader never sees a half-written entry.
            var tmp = $"{cache}.{Environment.ProcessId}.tmp";
            await File.WriteAllTextAsync(tmp, body);
            File.Move(tmp, cache, overwrite: true);
            return (node, DateTime.UtcNow);
        }
    }
}

// ---------------------------------------------------------------------------------------------
// facts: descriptive dump of what a company has filed and reported. No valuation, no rating.
// ---------------------------------------------------------------------------------------------

static class Facts
{
    public const string Purpose = "description only - not a valuation";
    static readonly (string name, string key)[] FlowKeys = [("revenue", K.Revenue), ("netIncome", K.NetIncome), ("operatingCashFlow", K.Cfo), ("capex", K.Capex)];
    static readonly string[] KeyForms = ["10-K", "10-Q", "S-1", "S-1/A", "424B4", "8-K"];
    static readonly string[] DebtParts = ["ltdNoncurrent", "ltdTotal", "ltdCurrent", "debtCurrent", "shortTerm"];

    // One reported value with its source. Start is null for balance-sheet (instant) values; Form/Filed/Tag are null when
    // the value comes from a fundamentals file rather than from SEC companyfacts.
    sealed record Fact(string? Tag, int TagIdx, DateTime? Start, DateTime End, double Val, string? Form, DateTime? Filed, string? Accn)
    {
        public double? Days => Start is { } s ? (End - s).TotalDays : null;
    }

    sealed class Figures
    {
        public readonly Dictionary<string, (Fact? annual, Fact? quarter, Fact? latest)> Flows = new();
        public Fact? Cash, Equity, Debt, Shares, RunwayCapex, PriorAnnualRevenue, PriorQuarterRevenue;
    }

    public static async Task Run(Args a)
    {
        if (a.Positional.Count != 1) throw new UsageException("facts: exactly one ticker or fundamentals.json required");
        var arg = a.Positional[0];
        var doc = File.Exists(arg) || arg.EndsWith(".json", StringComparison.OrdinalIgnoreCase) ? FromFile(arg) : await FromEdgar(a);
        if (a.Str("out") is { } path) File.WriteAllText(path, doc.ToJsonString(Kit.FileJson));
        Out.Write(doc);
    }

    static bool Better(Fact f, Fact best, bool longest)
    {
        int c = f.End.CompareTo(best.End);
        if (c == 0 && longest) c = f.Days!.Value.CompareTo(best.Days!.Value);
        if (c == 0) c = best.TagIdx.CompareTo(f.TagIdx); // the earlier tag in the fallback list wins
        if (c == 0) c = f.Filed!.Value.CompareTo(best.Filed!.Value); // then the latest filing (restatements)
        return c > 0;
    }

    // The fact with the latest period end among those accepted; with `longest`, the longest period ending then.
    static Fact? Best(IEnumerable<Fact> xs, Func<Fact, bool> ok, bool longest = false)
    {
        Fact? best = null;
        foreach (var f in xs)
            if (ok(f) && (best is null || Better(f, best, longest))) best = f;
        return best;
    }

    static bool Annual(Fact f) => f.Days is >= 330 and <= 400;
    static bool Quarter(Fact f) => f.Days is >= 80 and <= 100;
    static bool Near(DateTime a, DateTime b) => Math.Abs((a - b).TotalDays) <= 10;

    static async Task<JsonObject> FromEdgar(Args a)
    {
        var tickers = Kit.Tickers(a, "facts");
        if (tickers.Count != 1) throw new UsageException("facts: exactly one ticker or fundamentals.json required");
        var ticker = tickers[0];
        var ua = Kit.SecUserAgent(a).value
            ?? throw new UsageException("SEC requires a descriptive User-Agent with contact details: pass --user-agent \"Your Name your@email\", set SEC_USER_AGENT, or run `valuekit config --sec-user-agent \"Your Name your@email\"` once");
        using var http = Edgar.Client(ua);
        var map = await Edgar.CikMap(http);
        if (!map.TryGetValue(ticker.Replace('.', '-'), out var ct)) throw new InvalidOperationException($"{ticker}: {Edgar.NotFound}");
        var (facts, factsAt) = await Edgar.GetJsonAt(http, $"{Kit.SecData}/api/xbrl/companyfacts/CIK{ct.cik}.json", TimeSpan.FromHours(12));
        var subs = await Edgar.GetJson(http, $"{Kit.SecData}/submissions/CIK{ct.cik}.json", TimeSpan.FromHours(12));
        var gaap = facts?["facts"]?["us-gaap"] as JsonObject
            ?? throw new InvalidOperationException("no us-gaap facts (IFRS/foreign filer?) - use the web-research fallback");

        // Every form counts here (10-K, 10-Q, S-1, 424B4, ...): the point is what has been reported, and where.
        List<Fact> Read(JsonNode? concept, string unit, string tag, int idx)
        {
            var list = new List<Fact>();
            foreach (var x in concept?["units"]?[unit] as JsonArray ?? [])
            {
                if (x is null || J.Num(x["val"]) is not { } val) continue;
                if (!DateTime.TryParse(x["end"]?.ToString(), CultureInfo.InvariantCulture, DateTimeStyles.None, out var end)) continue;
                if (!DateTime.TryParse(x["filed"]?.ToString(), CultureInfo.InvariantCulture, DateTimeStyles.None, out var filed)) continue;
                DateTime? start = DateTime.TryParse(x["start"]?.ToString(), CultureInfo.InvariantCulture, DateTimeStyles.None, out var s) ? s : null;
                list.Add(new Fact(tag, idx, start, end, val, x["form"]?.ToString(), filed, x["accn"]?.ToString()));
            }
            return list;
        }
        List<Fact> All(IReadOnlyList<string> tags, bool flow, string unit = "USD")
            => tags.SelectMany((t, i) => Read(gaap[t], unit, t, i)).Where(f => flow == f.Start.HasValue).ToList();

        var fig = new Figures();
        var notes = new List<string>();
        foreach (var (name, key) in FlowKeys)
        {
            var xs = All(Edgar.Flow[key], true);
            fig.Flows[name] = (Best(xs, Annual), Best(xs, Quarter), Best(xs, _ => true, longest: true));
            if (name == "revenue")
            {
                if (fig.Flows[name].annual is { } ra) fig.PriorAnnualRevenue = Best(xs, f => Annual(f) && Near(f.End, ra.End.AddYears(-1)));
                if (fig.Flows[name].quarter is { } rq) fig.PriorQuarterRevenue = Best(xs, f => Quarter(f) && Near(f.End, rq.End.AddYears(-1)));
            }
            if (name == "capex" && fig.Flows["operatingCashFlow"].latest is { } cf) fig.RunwayCapex = Best(xs, f => f.Start == cf.Start && f.End == cf.End);
        }
        fig.Cash = Best(All(Edgar.Instant[K.Cash], false), _ => true);
        fig.Equity = Best(All(Edgar.Instant[K.Equity], false), _ => true);

        // Total debt on the latest date any debt concept is reported, combined as `edgar` combines it for a fiscal year.
        var debt = DebtParts.ToDictionary(k => k, k => All(Edgar.Instant[k], false));
        if (Best(debt.Values.SelectMany(x => x), _ => true) is { } latestDebt)
        {
            Fact? At(string k) => Best(debt[k], f => f.End == latestDebt.End);
            Fact? nc = At("ltdNoncurrent"), cur = At("ltdCurrent"), st = At("shortTerm"), tot = At("ltdTotal");
            if (cur is null && At("debtCurrent") is { } dc) { cur = dc; st = null; } // DebtCurrent already includes short-term debt
            var used = (nc is not null ? new[] { nc, cur, st } : tot is not null ? [tot, st] : cur is not null ? [cur, st] : new[] { st }).Where(f => f is not null).Select(f => f!).ToList();
            var first = used[0];
            fig.Debt = new Fact("derived: " + string.Join(" + ", used.Select(f => f.Tag)), 0, null, latestDebt.End, used.Sum(f => f.Val), first.Form, first.Filed, first.Accn);
            notes.Add("totalDebt excludes operating-lease liabilities.");
        }
        else notes.Add("totalDebt: no debt concept is tagged - unknown, not zero.");

        // Shares outstanding from the latest filing's cover page (dei), checked against diluted shares as `edgar` does; several
        // classes on the same filing are summed.
        var cover = Read(facts?["facts"]?["dei"]?["EntityCommonStockSharesOutstanding"], "shares", "dei:EntityCommonStockSharesOutstanding", 0);
        if (Best(cover.Select(f => f with { End = f.Filed!.Value }), _ => true) is { } latestCover)
        {
            var sameFiling = cover.Where(f => f.Accn == latestCover.Accn).ToList();
            var end = sameFiling.Max(f => f.End);
            fig.Shares = latestCover with { End = end, Val = sameFiling.Where(f => f.End == end).Sum(f => f.Val) };
        }
        var diluted = Edgar.LatestDiluted(Edgar.Flow[K.SharesDiluted].Select(t => Read(gaap[t], "shares", t, 0)
            .Select(f => new Edgar.Fact(f.Start, f.End, f.Val, f.Form ?? "", f.Filed!.Value, f.Accn, t))));
        var (shareSource, sharesNote) = Edgar.PickShareCount(fig.Shares is { } fs ? (fs.Val, fs.End) : null, diluted, fig.Flows["netIncome"].annual?.End);
        if (shareSource != Edgar.ShareSource.Cover)
            fig.Shares = shareSource == Edgar.ShareSource.Diluted ? new Fact(diluted!.Tag, 0, diluted.Start, diluted.End, diluted.Val, diluted.Form, diluted.Filed, diluted.Accn) : null;
        if (sharesNote is not null) notes.Add(sharesNote);

        var (scopeReasons, scopeWarning) = (new List<string>(), (string?)null);
        try { (scopeReasons, scopeWarning) = Analytics.MethodScope(await Edgar.Build(http, ticker, ct.cik, ct.title, 10)); }
        catch (InvalidOperationException ex)
        {
            scopeReasons.Add($"track record: {ex.Message} - no fiscal year has been reported in the company's own 10-K ({Analytics.ScopeMinYears} required)");
        }

        var fye = subs?["fiscalYearEnd"]?.ToString();
        var head = new JsonObject
        {
            ["purpose"] = Purpose, ["ticker"] = ticker, ["name"] = ct.title, ["cik"] = ct.cik, ["sic"] = J.Int(subs?["sic"]),
            ["sicDescription"] = subs?["sicDescription"]?.ToString(),
            ["fiscalYearEnd"] = fye is { Length: 4 } ? $"{fye[..2]}-{fye[2..]}" : fye,
            ["source"] = $"SEC EDGAR companyfacts and submissions CIK{ct.cik}", ["fetchedAt"] = factsAt.ToString("yyyy-MM-ddTHH:mm:ssZ"),
            ["units"] = "USD as filed (whole dollars, not millions); shares in units",
            ["filings"] = Filings(subs, notes),
        };
        notes.Insert(0, "figures are as reported in the cited filing (form, accn, filed): nothing is normalised, adjusted or forecast.");
        notes.Insert(1, "cash-flow lines in a 10-Q are year-to-date, so their `quarter` figure is usually the first fiscal quarter: read `latestPeriod` for the newest.");
        return Render(head, fig, scopeReasons, scopeWarning, notes);
    }

    static JsonObject? Filings(JsonNode? subs, List<string> notes)
    {
        if (subs?["filings"]?["recent"] is not JsonObject rec || rec["form"] is not JsonArray forms || rec["filingDate"] is not JsonArray dates)
        {
            notes.Add("the SEC submissions index lists no filings: filing history not available.");
            return null;
        }
        var rows = forms.Select((x, i) => (form: x?.ToString() ?? "", date: i < dates.Count ? dates[i]?.ToString() ?? "" : "")).ToList();
        bool older = subs["filings"]!["files"] is JsonArray { Count: > 0 };
        if (older) notes.Add("older filings are paged outside the SEC's recent list and are not counted in `filings`.");
        JsonNode? Edge(string form, bool last)
        {
            var ds = rows.Where(r => r.form == form && r.date.Length > 0).Select(r => r.date).OrderBy(d => d, StringComparer.Ordinal).ToList();
            return ds.Count == 0 ? null : last ? ds[^1] : ds[0];
        }
        return new JsonObject
        {
            ["listed"] = rows.Count, ["olderFilingsNotListed"] = older,
            ["own10K"] = rows.Count(r => r.form.StartsWith("10-K") && !r.form.EndsWith("/A")),
            ["forms"] = new JsonObject(KeyForms.Select(k => KeyValuePair.Create(k, (JsonNode?)new JsonObject
                { ["count"] = rows.Count(r => r.form == k), ["first"] = Edge(k, false), ["last"] = Edge(k, true) }))),
            ["byForm"] = new JsonObject(rows.GroupBy(r => r.form).OrderBy(g => g.Key, StringComparer.Ordinal).Select(g => KeyValuePair.Create(g.Key, (JsonNode?)g.Count()))),
        };
    }

    static JsonObject FromFile(string path)
    {
        var f = Fundamentals.Load(path);
        var fig = new Figures();
        var ly = f.Years.LastOrDefault(y => y.End is not null);
        var py = ly is null ? null : f.Years.TakeWhile(y => y != ly).LastOrDefault(y => y.End is not null);
        Fact? Of(Year? y, string k) => y?[k] is { } v ? new Fact(null, 0, null, y.End!.Value, v, null, null, y.Accn) : null;
        foreach (var (name, key) in FlowKeys) fig.Flows[name] = (Of(ly, key), null, Of(ly, key));
        fig.PriorAnnualRevenue = Of(py, K.Revenue);
        fig.RunwayCapex = Of(ly, K.Capex);
        fig.Cash = Of(ly, K.Cash); fig.Equity = Of(ly, K.Equity); fig.Debt = Of(ly, K.TotalDebt);
        if (f.SharesOutstanding is { } so && ly is not null) fig.Shares = new Fact(null, 0, null, ly.End!.Value, so, null, null, null);
        var (scopeReasons, scopeWarning) = Analytics.MethodScope(f);
        var head = new JsonObject
        {
            ["purpose"] = Purpose, ["ticker"] = f.Ticker, ["name"] = f.Name, ["cik"] = f.Cik, ["sic"] = f.Sic, ["sicDescription"] = f.SicDescription,
            ["fiscalYearEnd"] = ly?.End?.ToString("MM-dd"), ["source"] = $"fundamentals file ({f.Source})", ["fetchedAt"] = f.FetchedAt, ["units"] = "the fundamentals file's own units (files written by valuekit edgar/fetch: whole USD, shares in units; hand-filled files: see their notes)", ["filings"] = null,
        };
        var notes = new List<string>
        {
            "figures come from the fundamentals file's latest fiscal year (annual only): form and filing date are not recorded there, and `accn` is the first 10-K that reported the year. For filing history and interim figures run `valuekit facts <TICKER>`.",
        };
        notes.AddRange(f.Notes);
        return Render(head, fig, scopeReasons, scopeWarning, notes);
    }

    static JsonObject? Fig(Fact? f) => f is null ? null : new JsonObject
    {
        ["value"] = f.Val, ["periodStart"] = f.Start?.ToString("yyyy-MM-dd"), ["periodEnd"] = f.End.ToString("yyyy-MM-dd"),
        ["form"] = f.Form, ["filed"] = f.Filed?.ToString("yyyy-MM-dd"), ["accn"] = f.Accn, ["concept"] = f.Tag,
    };

    static JsonObject? Growth(Fact? now, Fact? prior) => now is not null && prior is { Val: > 0 }
        ? new JsonObject { ["value"] = Out.R(now.Val / prior.Val - 1), ["periodEnd"] = now.End.ToString("yyyy-MM-dd"), ["priorPeriodEnd"] = prior.End.ToString("yyyy-MM-dd") }
        : null;

    // Cash runway: only when the latest reported cash-flow period burned cash. An estimate, labelled as one.
    static (JsonObject? runway, string? note) Runway(Figures fig)
    {
        if (fig.Flows["operatingCashFlow"].latest is not { } cfo) return (null, "not computable: no operating cash flow reported");
        var capex = fig.RunwayCapex;
        var fcf = cfo.Val - Math.Abs(capex?.Val ?? 0);
        if (fcf >= 0) return (null, "not applicable: operating cash flow minus capex is not negative in the latest reported period");
        if (fig.Cash is not { } cash) return (null, "not computable: no cash balance reported");
        double days = cfo.Days ?? 365, burn = -fcf * 365 / days, years = cash.Val / burn;
        return (new JsonObject
        {
            ["estimate"] = true,
            ["basis"] = "cash / annualised burn; burn = -(operating cash flow - |capex|) over the latest reported cash-flow period x 365 / days in the period",
            ["periodStart"] = cfo.Start?.ToString("yyyy-MM-dd"), ["periodEnd"] = cfo.End.ToString("yyyy-MM-dd"), ["periodDays"] = days,
            ["operatingCashFlow"] = cfo.Val, ["capex"] = capex?.Val, ["freeCashFlow"] = fcf, ["annualisedBurn"] = Out.R(burn, 2),
            ["cash"] = cash.Val, ["cashAsOf"] = cash.End.ToString("yyyy-MM-dd"), ["years"] = Out.R(years, 2), ["months"] = Out.R(years * 12, 1),
            ["caveats"] = "an estimate, not a forecast: it ignores cash raised or spent after the cash date, undrawn credit, seasonality and any change in the burn rate"
                        + (capex is null ? "; capex is not reported for the period, so operating cash flow alone was used" : ""),
        }, null);
    }

    static JsonObject Render(JsonObject head, Figures fig, List<string> scopeReasons, string? scopeWarning, List<string> notes)
    {
        var figures = new JsonObject();
        foreach (var (name, _) in FlowKeys)
            figures[name] = new JsonObject { ["annual"] = Fig(fig.Flows[name].annual), ["quarter"] = Fig(fig.Flows[name].quarter), ["latestPeriod"] = Fig(fig.Flows[name].latest) };
        figures["cash"] = Fig(fig.Cash); figures["totalDebt"] = Fig(fig.Debt); figures["equity"] = Fig(fig.Equity); figures["sharesOutstanding"] = Fig(fig.Shares);
        if (fig.Cash is { } c && fig.Debt is { } d && c.End != d.End)
            notes.Add($"totalDebt is as of {d.End:yyyy-MM-dd} and cash as of {c.End:yyyy-MM-dd}: do not net them without checking the filings.");
        var (runway, runwayNote) = Runway(fig);
        bool outOfMethod = scopeReasons.Count > 0;
        head["figures"] = figures;
        head["revenueGrowth"] = new JsonObject
        {
            ["annualYoY"] = Growth(fig.Flows["revenue"].annual, fig.PriorAnnualRevenue),
            ["quarterYoY"] = Growth(fig.Flows["revenue"].quarter, fig.PriorQuarterRevenue),
        };
        head["cashRunway"] = runway;
        head["cashRunwayNote"] = runwayNote;
        head["methodScope"] = new JsonObject
        {
            ["status"] = outOfMethod ? "out-of-method" : "in-method",
            ["reasons"] = new JsonArray(scopeReasons.Select(x => (JsonNode?)x).ToArray()),
            ["warning"] = scopeWarning,
            ["next"] = outOfMethod
                ? "outside StockVal's scope: do not rate or value it. The investment-thesis skill is the only route for it."
                : "inside StockVal's scope: use `valuekit screen` / `valuekit evaluate`. A thesis is not a substitute for a failed value gate.",
        };
        head["notes"] = new JsonArray(notes.Select(x => (JsonNode?)x).ToArray());
        head["disclaimer"] = "Descriptive facts from filings, not a valuation, rating or recommendation. Educational use only - not financial advice.";
        return head;
    }
}

// ---------------------------------------------------------------------------------------------
// implied: reverse DCF. What the current price requires you to believe - never what the company is worth.
// ---------------------------------------------------------------------------------------------

static class Implied
{
    public static void Run(Args a)
    {
        double price = a.Req("price"), shares = a.Req("shares"), netCash = a.Num("net-cash") ?? 0, rr = a.Num("rr") ?? 0.10;
        int years = a.Int("years", 10);
        double? multipleArg = a.Num("terminal-multiple"), growth = a.Num("terminal-growth");
        double? fcfNow = a.Num("fcf"), revenue = a.Num("revenue"), margin = a.Num("margin-target"), revGrowth = a.Num("revenue-growth");
        if (price <= 0 || shares <= 0) throw new UsageException("implied: --price and --shares must be positive");
        if (years < 1 || years > 50) throw new UsageException("implied: --years must be between 1 and 50");
        if (rr <= 0 || rr >= 1) throw new UsageException("implied: --rr must be between 0 and 1");
        if (multipleArg is not null && growth is not null) throw new UsageException("implied: give --terminal-multiple or --terminal-growth, not both");
        if (multipleArg is <= 0) throw new UsageException("implied: --terminal-multiple must be positive");
        if (growth is { } g0 && rr - g0 <= 1e-9) throw new UsageException("implied: --terminal-growth must be below --rr");
        if (revenue is null && (margin is not null || revGrowth is not null)) throw new UsageException("implied: --margin-target and --revenue-growth need --revenue");
        if (revenue is not null && margin is null && revGrowth is null) throw new UsageException("implied: --revenue needs --margin-target and/or --revenue-growth");
        if (revenue is <= 0) throw new UsageException("implied: --revenue must be positive");
        if (margin is <= 0 or > 1) throw new UsageException("implied: --margin-target must be above 0 and at most 1");
        if (revGrowth is <= -1) throw new UsageException("implied: --revenue-growth must be above -100%");

        double cap = price * shares, ev = cap - netCash;
        if (ev <= 0) throw new RefusalException($"net cash {netCash} covers the market capitalisation {cap}: the price requires no future cash flow, so there is nothing to solve");

        // Terminal value in year n as a multiple of that year's free cash flow: given, or Gordon growth (1 + g) / (r - g).
        double? Multiple(double r) => growth is { } g ? (r - g > 1e-9 ? (1 + g) / (r - g) : null) : multipleArg ?? 15;
        // No free cash flow is assumed before year n, so the enterprise value compounds at rr until the terminal year.
        double? Fcf(double r, int n) => Multiple(r) is { } m ? ev * Math.Pow(1 + r, n) / m : null;
        double? Cagr(double? end, double? start, int n) => end is > 0 && start is > 0 ? Math.Pow(end.Value / start.Value, 1.0 / n) - 1 : null;
        double? RevenueAt(double? fcf) => fcf is { } f && margin is { } m ? f / m : null;

        var need = Fcf(rr, years)!.Value;
        var grid = new JsonArray();
        foreach (var d in new[] { -0.02, 0.0, 0.02 })
            foreach (var n in new[] { 7, 10, 15 })
            {
                var r = rr + d;
                var f = r > 0 ? Fcf(r, n) : null;
                grid.Add(new JsonObject
                {
                    ["rr"] = Out.R(r), ["years"] = n, ["requiredFcf"] = Out.R(f, 2), ["impliedFcfCagr"] = Out.R(Cagr(f, fcfNow, n)),
                    ["requiredRevenue"] = Out.R(RevenueAt(f), 2), ["impliedRevenueCagr"] = Out.R(Cagr(RevenueAt(f), revenue, n)),
                });
            }

        JsonObject? rev = null;
        if (revenue is { } r0)
        {
            rev = new JsonObject { ["revenueNow"] = r0 };
            if (margin is { } m)
            {
                rev["atFcfMargin"] = new JsonObject
                {
                    ["fcfMargin"] = m, ["requiredRevenue"] = Out.R(need / m, 2), ["impliedRevenueCagr"] = Out.R(Cagr(need / m, r0, years)),
                    ["revenueMultipleOfToday"] = Out.R(need / m / r0, 2),
                };
            }
            if (revGrowth is { } rg)
            {
                var revN = r0 * Math.Pow(1 + rg, years);
                rev["atRevenueGrowth"] = new JsonObject { ["revenueGrowth"] = rg, ["revenueInYear"] = Out.R(revN, 2), ["requiredFcfMargin"] = Out.R(need / revN) };
            }
        }

        Out.Write(new JsonObject
        {
            ["purpose"] = "what the current price requires you to believe - not a valuation",
            ["inputs"] = new JsonObject
            {
                ["price"] = price, ["shares"] = shares, ["marketCap"] = cap, ["netCash"] = netCash, ["enterpriseValue"] = ev, ["rr"] = rr, ["years"] = years,
                ["terminal"] = growth is { } tg
                    ? new JsonObject { ["method"] = "growth", ["terminalGrowth"] = tg, ["multipleOfFcf"] = Out.R(Multiple(rr)) }
                    : new JsonObject { ["method"] = "multiple", ["multipleOfFcf"] = multipleArg ?? 15 },
                ["fcfNow"] = fcfNow,
            },
            ["required"] = new JsonObject
            {
                ["year"] = years, ["freeCashFlow"] = Out.R(need, 2), ["freeCashFlowPerShare"] = Out.R(need / shares),
                ["fcfYieldOnTodaysMarketCap"] = Out.R(need / cap),
                ["impliedFcfCagr"] = Out.R(Cagr(need, fcfNow, years)),
                ["impliedFcfCagrNote"] = fcfNow is > 0 ? null : fcfNow is null ? "no --fcf supplied: growth from today's free cash flow is not computed"
                    : "today's free cash flow is not positive: a growth rate from it is undefined - the company must first reach break-even",
            },
            ["revenue"] = rev,
            ["sensitivity"] = grid,
            ["assumptions"] = new JsonArray(
                "enterprise value = price x shares - net cash",
                "no free cash flow is paid out before the terminal year, so the whole enterprise value must compound at rr until then",
                "in the terminal year the business is worth the stated multiple of that year's free cash flow",
                "no further share issuance: dilution raises the cash flow the company must earn for today's price to hold"),
            ["notProvided"] = "No fair value, target price or expected value: this is arithmetic on the current price, not an estimate of what the company is worth.",
            ["disclaimer"] = "Educational arithmetic, not financial advice. Whether these beliefs are reasonable is a judgement this command does not make.",
        });
    }
}

// ---------------------------------------------------------------------------------------------
// stockval: one-off formula
// ---------------------------------------------------------------------------------------------

static class StockValCmd
{
    public static void Run(Args a)
    {
        double e = a.Req("equity"), apc = a.Req("apc"), rr = a.Req("rr"), payout = a.Req("payout"), gu = a.Num("gross-up") ?? 1.0;
        var v = Analytics.StockVal(e, apc, rr, payout, gu);
        var price = a.Num("price");
        var sens = new[] { -0.02, 0.0, 0.02 }.Where(d => rr + d > 0.005).Select(d => new { rr = Out.R(rr + d), value = Out.R(Analytics.StockVal(e, apc, rr + d, payout, gu), 2) });
        var (irr, note) = price is { } p ? Analytics.ImpliedReturn(e, apc, payout, p, gu) : (null, null);
        Out.Write(new
        {
            inputs = new { equityPerShare = e, apc, rr, payout, d = Out.R(apc * payout), ri = Out.R(apc - apc * payout), grossUp = gu },
            value = Out.R(v, 2),
            valueToEquity = Out.R(e != 0 ? v / e : null),
            priceGapPct = price is { } pp && pp > 0 ? Out.R(v / pp - 1) : null,
            impliedReturn = Out.R(irr), impliedReturnNote = note,
            rrSensitivity = sens,
            rule = apc <= 0 ? "APC <= 0: no earnings-based value (StockVal floored at 0)" : apc > rr ? "APC > RR: worth more than book equity" : apc < rr ? "APC < RR: worth less than book equity" : "APC = RR: worth book equity",
        });
    }
}

// ---------------------------------------------------------------------------------------------
// evaluate: single-company scoring, scenarios, confidence, rating
// ---------------------------------------------------------------------------------------------

static class Evaluate
{
    public static readonly (string grade, double buyDiscount, double sellPremium)[] Bands =
    [
        ("High", 0.20, 0.25), ("Medium", 0.30, 0.35), ("Low", 0.40, 0.55), ("Very Low", double.PositiveInfinity, 0.75),
    ];

    public static void Run(Args a)
    {
        if (a.Positional.Count == 0) throw new UsageException("evaluate: fundamentals.json required");
        var (amendOff, amendArg) = Amendments.Option(a);
        var f = Fundamentals.Load(a.Positional[0]);
        var ctx = J.LoadOpt(a.Str("context")) ?? new JsonObject();
        ApplyUnusualItems(f, ctx["unusualItems"]); // before the amendments, so an amendment wins
        if (!amendOff && Amendments.PathFor(a.Positional[0], f.Ticker, amendArg) is { } amendPath)
            Amendments.Apply(f, Amendments.Load(amendPath));
        var price = a.Num("price") ?? J.Num(ctx["price"]) ?? throw new UsageException("--price required (use Alpaca get_stock_snapshot)");
        // Conservative-only context: next to --rr, a context rr may raise the required return freely, but lowers it only
        // with "userConfirmedUpward": true (a lower rr raises the value). Without --rr the context rr is the rr.
        double? rrArg = a.Num("rr"), rrCtx = J.Num(ctx["rr"]);
        var rrGiven = rrArg ?? rrCtx;
        string? rrNote = null;
        if (rrArg is { } ra && rrCtx is { } rc && rc > ra)
        {
            rrGiven = rc;
            rrNote = $"context rr {rc:P1} is above --rr {ra:P1}: the higher (more conservative) value is used";
        }
        else if (rrArg is { } ra2 && rrCtx is { } rc2 && rc2 < ra2)
        {
            if (UpwardConfirmed(ctx)) { rrGiven = rc2; rrNote = $"context rr {rc2:P1} is below --rr {ra2:P1} and is used because userConfirmedUpward is set"; }
            else rrNote = $"context rr {rc2:P1} is below --rr {ra2:P1}: ignored, --rr is used (a lower rr raises the value; it needs \"userConfirmedUpward\": true in the context after the user confirms)";
        }
        var asOf = a.Str("asof") is { } s ? J.UtcDate(s) : DateTime.UtcNow.Date;
        var res = Compute(f, ctx, price, rrGiven ?? 0.10, asOf);
        if (rrGiven is null) res["warnings"]!.AsArray().Insert(0, "rr not supplied: defaulted to 10% (plugin fallback, below McNiven's 12-16% range) - choose RR deliberately");
        if (rrNote is not null) res["warnings"]!.AsArray().Insert(0, rrNote);
        Out.Write(res);
    }

    // Context adjustments that raise the value (an apcOverride above the computed base APC, an rr below --rr) apply only
    // when the user has confirmed them; adjustments that lower it (thesis-sourced or not) always apply.
    static bool UpwardConfirmed(JsonNode ctx) => J.Bool(ctx["userConfirmedUpward"], "userConfirmedUpward") ?? false;

    const int CashFlowMaxAgeDays = 160; // a quarter plus a large filer's 10-K deadline (60 days) and some slack

    public static JsonObject Compute(Fundamentals f, JsonNode ctx, double price, double rr, DateTime asOf)
    {
        var warnings = new List<string>();
        var flags = new List<string>();
        if (f.Amendments.Count > 0) warnings.Add(Amendments.Warning(f));
        warnings.AddRange(Analytics.ShareCountWarnings(f).Except(f.Notes)); // the notes are listed below

        var (scopeReasons, scopeWarning) = Analytics.MethodScope(f);
        if (scopeReasons.Count > 0)
            throw new RefusalException($"out-of-method: {f.Ticker}: {string.Join("; ", scopeReasons)} - outside StockVal's scope, do not rate it", "out-of-method", scopeReasons);
        if (scopeWarning is not null) warnings.Add(scopeWarning);
        if (f.Years.Count < Analytics.ReviewYears) warnings.Add($"only {f.Years.Count} years of data; McNiven's review period is {Analytics.ReviewYears}");
        if (f.Years[^1].End is null) throw new RefusalException($"{f.Ticker}: latest fiscal year has no end date, so staleness cannot be checked; add 'end' (yyyy-MM-dd) to each year");
        if (f.Years[^1].End is { } lastEnd && (asOf - lastEnd).TotalDays > 456)
            throw new RefusalException($"{f.Ticker}: latest fiscal year ends {lastEnd:yyyy-MM-dd}, more than 15 months before {asOf:yyyy-MM-dd}; refresh fundamentals");
        if (f.Years.TakeLast(Analytics.ReviewYears).All(y => y[K.UnusualItems] is null))
            warnings.Add("no unusual-item adjustments supplied: NROE equals reported ROE");

        bool inclBuybacks = J.Bool(ctx["payoutIncludesBuybacks"], "payoutIncludesBuybacks") ?? true;
        var missingCore = K.Core.Select(k => (k, yrs: f.Years.TakeLast(Analytics.ReviewYears).Where(y => y[k] is null).Select(y => y.Fy).ToList()))
            .Where(x => x.yrs.Count > 0).Select(x => $"{x.k} (FY{string.Join(", FY", x.yrs)})").ToList();
        if (missingCore.Count > 0) warnings.Add($"missing core fields in the review period: {string.Join("; ", missingCore)} - affected metrics are omitted, not zero-filled");
        double grossUp = J.Num(ctx["frankingGrossUp"]) ?? 1.0;
        var pm = Analytics.PerYear(f, inclBuybacks);
        var nroeAll = Analytics.Last(pm.Select(m => m.Nroe), 10);
        var nroe5 = Analytics.Last(pm.Select(m => m.Nroe), Analytics.ReviewYears);
        var roicAll = Analytics.Last(pm.Select(m => m.Roic), 10);
        var roic5 = Analytics.Last(pm.Select(m => m.Roic), Analytics.ReviewYears);
        var e = Analytics.EquityPerShare(f);
        var ly = f.Years[^1];
        bool equityUsable = !Analytics.RoicMode(f);
        // The returns series behind profitability, persistence, stability, the value test and APC: NROE normally; ROIC when
        // equity is too thin for NROE (NROE is then inflated, or undefined for negative equity).
        string metric; List<double> retAll, ret5;
        if (equityUsable)
        {
            (metric, retAll, ret5) = ("NROE", nroeAll, nroe5);
            if (ret5.Count < 3) throw new RefusalException($"{f.Ticker}: NROE could not be computed for 3+ years (net income missing or average equity not positive)");
        }
        else if (roic5.Count >= 3) (metric, retAll, ret5) = ("ROIC", roicAll, roic5);
        else if (nroe5.Count >= 3) (metric, retAll, ret5) = ("NROE", nroeAll, nroe5); // ROIC not computable: score on NROE, but produce no StockVal
        else throw new RefusalException($"{f.Ticker}: equity is negative or 10% or less of assets, and neither ROIC nor NROE could be computed for 3+ years");
        var payout5 = Analytics.Last(pm.Select(m => m.Payout), Analytics.ReviewYears);
        var medRet = Stat.Median(ret5)!.Value;
        var cv = Stat.Cv(ret5);
        var medPayout = Stat.Median(payout5) ?? 0.0;
        if (payout5.Count == 0) warnings.Add("no dividend/buyback data: payout assumed 0, i.e. all earnings treated as reinvested - this RAISES StockVal; supply dividendsPaid/buybacks (0 if truly none)");
        else if (payout5.Count < ret5.Count) warnings.Add($"payout known for only {payout5.Count} of {ret5.Count} review years");

        if (equityUsable && medRet > 0.60) warnings.Add($"median NROE {medRet:P0} is inflated by a shrunken equity base (buybacks/intangibles): StockVal likely overstates value; weigh the cross-checks");
        if (!equityUsable) flags.Add("LOW_OR_NEGATIVE_EQUITY: StockVal is unreliable (buybacks/intangibles shrink book equity); ROIC fallback shown, rely on cross-checks");

        // --- StockVal scenarios
        // Normal mode: E = equity/share, APC from the NROE series. ROIC fallback (equity unusable): E = invested capital/share,
        // APC from the ROIC series, and net debt/share is subtracted so the result is still an equity value per share.
        var apcOverride = J.Num(ctx["apcOverride"]);
        double? capPs = e, netDebtPs = 0;
        if (!equityUsable)
        {
            var sh = Analytics.SharesForValuation(f);
            double? icps = sh is > 0 ? ((ly[K.Equity] ?? 0) + (ly[K.TotalDebt] ?? 0) - (ly[K.Cash] ?? 0)) / sh : null;
            if (metric == "ROIC" && icps is > 0)
            {
                capPs = icps;
                netDebtPs = ((ly[K.TotalDebt] ?? 0) - (ly[K.Cash] ?? 0)) / sh!.Value;
            }
            else { capPs = null; warnings.Add("ROIC fallback not computable (needs 3+ years of ROIC and positive invested capital): no StockVal scenarios produced"); }
        }
        else if (e is null) warnings.Add("equity/share unavailable (latest equity or shares missing): no StockVal scenarios produced");
        double med = medRet, sdS = Stat.StDev(ret5), lastS = ret5[^1], recentS = ret5.TakeLast(2).Average();
        // Base APC: the 5y median, haircut halfway toward the latest year when returns are falling.
        var computedApc = lastS < med ? (med + lastS) / 2 : med;
        bool apcUpward = apcOverride is { } ao && ao > computedApc;
        if (apcUpward && !UpwardConfirmed(ctx))
        {
            warnings.Add($"apcOverride {apcOverride:P1} is above the computed base APC {computedApc:P1}: ignored, the computed APC is used (an upward override needs \"userConfirmedUpward\": true in the context after the user confirms)");
            apcOverride = null;
        }
        var baseApc = apcOverride ?? computedApc;
        var bearApc = Math.Max(0, Math.Min(retAll.Min(), med - (double.IsNaN(sdS) ? 0 : sdS)));
        var bullApc = Math.Max(med, recentS);
        double rrBear = rr + 0.02, rrBull = Math.Max(0.04, rr - 0.01);
        double? V(double apc, double r) => capPs is { } c ? Math.Max(0, Analytics.StockVal(c, apc, r, medPayout, grossUp) - netDebtPs!.Value) : null;
        var vBear = V(bearApc, rrBear); var vBase = V(baseApc, rr); var vBull = V(bullApc, rrBull);
        var primaryBase = vBase;

        var sens = new JsonArray();
        foreach (var d in new[] { -0.02, 0.0, 0.02 })
            if (rr + d > 0.02) sens.Add(new JsonObject { ["rr"] = Out.R(rr + d), ["value"] = Out.R(V(baseApc, rr + d), 2) });

        // Implied return: the RR at which the (mode-appropriate) base value equals the price.
        double? implied = null; string? impliedNote = null;
        if (capPs is not > 0 || baseApc <= 0) impliedNote = "undefined: no positive capital base or APC";
        else
        {
            double F(double r) => Analytics.StockVal(capPs.Value, baseApc, r, medPayout, grossUp) - netDebtPs!.Value - price;
            if (F(0.005) < 0) impliedNote = "below 0.5%: price exceeds value at any sensible required return";
            else if (F(1.0) > 0) impliedNote = "above 100%";
            else implied = Stat.Bisect(F, 0.005, 1.0);
        }

        // --- Cross-checks
        var shares = Analytics.SharesForValuation(f);
        var fcf3 = Analytics.Last(pm.Select(m => m.Fcf), 3);
        var oe = Analytics.LatestOwnerEarnings(f, warnings);
        double? fcfPs = oe is not null && shares is > 0 ? oe.Value / shares : null;
        // One year can be unusual (working capital, a tax or legal payment), so the 3-year median is shown beside it.
        var oe3 = Analytics.Last(pm.Zip(f.Years, (m, y) => m.Fcf - Math.Abs(y[K.ShareBasedComp] ?? 0)), 3);
        double? fcfPs3 = oe3.Count == 3 && shares is > 0 ? Stat.Median(oe3) / shares : null;
        if (fcfPs is not null && fcfPs3 is > 0 && fcfPs / fcfPs3 is not (>= 2 / 3.0 and <= 1.5))
            warnings.Add($"owner earnings a share ({fcfPs:F2}) are {fcfPs / fcfPs3:F1} times their 3-year median ({fcfPs3:F2}): the DCF starts from the latest twelve months, so check that "
                       + "nothing one-off (working capital, a tax or legal payment, a capex peak) drives them");
        if (oe?.End is { } oeEnd && (asOf - oeEnd).TotalDays > CashFlowMaxAgeDays)
            warnings.Add($"the owner-earnings DCF starts from cash flows to {oeEnd:yyyy-MM-dd}, and a newer 10-Q or 10-K is probably out by {asOf:yyyy-MM-dd}: re-fetch, or add `interim` to a hand-filled file");
        var sustG = Stat.Clamp(baseApc * (1 - medPayout), 0, 0.15);
        double? dcf = fcfPs is { } fp ? Analytics.Dcf(fp, sustG, rr) : null;
        double? impliedGrowth = fcfPs is { } fp2 && fp2 > 0 ? Stat.Bisect(g => (Analytics.Dcf(fp2, g, rr) ?? double.NaN) - price, -0.5, 0.6) : null;
        var multiples = J.Num(ctx["crossChecks"]?["multiplesValue"]);
        var models = new[] { primaryBase, dcf, multiples }.Where(x => x is > 0).Select(x => x!.Value).ToList();
        if (fcfPs is <= 0 && !f.IsFinancial && models.Count > 0)
        {
            models.Add(0); // "worth nothing on its cash flow" is disagreement, not a missing model
            warnings.Add("owner earnings are not positive: the DCF gives no value and counts as 0 in the model agreement");
        }
        double agreement = models.Count >= 2 ? Stat.Clamp(1 - (Stat.Cv(models) ?? 1), 0, 1) : 0.5;
        if (models.Count < 2) warnings.Add("fewer than two valuation models available: model agreement set to a neutral 0.5");

        // --- Forensics
        var pf = Forensic.F(f);
        var (z, zone, zNote) = Forensic.AltmanZ(f, price);
        var (m, mParts, mNote) = Forensic.BeneishM(f);
        if (zNote is not null) warnings.Add(zNote);
        if (mNote is not null) warnings.Add($"Beneish: {mNote}");

        // --- Price risk
        var (closes, ppy, seriesProblem) = Prices.Series(ctx["priceHistory"] ?? ctx["weeklyCloses"], f.Ticker);
        if (seriesProblem is not null) warnings.Add(seriesProblem);
        var mdd = Prices.MaxDrawdown(closes);
        var vol = Prices.AnnualVol(closes, ppy);
        if (closes.Count == 0) warnings.Add("no price history supplied: volatility/drawdown omitted");

        // --- Sub-scores (0-100, null = unavailable and re-weighted away)
        var q = ctx["qualitative"];
        double? Rub(string k) => J.Num(q?[k]) is { } v ? Stat.Clamp(v, 0, 5) / 5 * 100 : null;
        static double? Avg(params double?[] xs) { var v = xs.Where(x => x.HasValue).Select(x => x!.Value).ToList(); return v.Count == 0 ? null : v.Average(); }

        var spreadPts = (medRet - rr) * 100;
        double? sProfit = Stat.Map(spreadPts, (0, 0), (5, 50), (15, 100)) * (cv is > 0.35 ? Math.Max(0.5, 1 - (cv.Value - 0.35)) : 1);
        double? mos = primaryBase is > 0 ? (primaryBase - price) / primaryBase : null;
        double? sValue = mos is { } mo ? Stat.Map(mo, (-0.15, 0), (0, 40), (0.40, 100)) : 0;
        double persistence = retAll.Count(x => x > rr) / (double)retAll.Count * 100;
        double? sQuality = Avg(persistence, Avg(Rub("moat"), Rub("runway")));
        double? ndFcf = null;
        if (!f.IsFinancial && fcf3.Count > 0 && f.Years[^1][K.TotalDebt] is null) warnings.Add("totalDebt missing for the latest year: net debt/FCF not scored");
        else if (!f.IsFinancial && fcf3.Count > 0)
        {
            var nd = f.Years[^1][K.TotalDebt]!.Value - (f.Years[^1][K.Cash] ?? 0);
            ndFcf = fcf3[^1] > 0 ? nd / fcf3[^1] : nd > 0 ? 99 : -1; // 99 = debt with no FCF, -1 = net cash
        }
        double? sFin = Avg(pf.Score is { } ps ? ps * 100 / 9.0 : null,
                           zone switch { "safe" => 100, "grey" => 50, "distress" => 0, _ => null },
                           ndFcf is { } ndf ? Stat.Map(ndf, (0, 100), (4, 0)) : null);
        var epsSeries = pm.Select(x => x.EquityPerShare).ToList();
        var epsVals = epsSeries.Where(x => x is > 0).ToList();
        double? epsCagr = epsVals.Count >= 3 ? Stat.Cagr(epsVals[0], epsVals[^1], epsVals.Count - 1) : null;
        var revs = f.Years.Select(y => y[K.Revenue]).Where(x => x is > 0).ToList();
        double? revCagr = revs.Count >= 3 ? Stat.Cagr(revs[0], revs[^1], revs.Count - 1) : null;
        double GMap(double g) => Stat.Map(g, (-0.05, 0), (0, 25), (0.15, 100));
        double? sGrowth = Avg(epsCagr is { } g1 ? GMap(g1) : null, revCagr is { } g2 ? GMap(g2) : null, GMap(baseApc * (1 - medPayout)), Rub("tam"));
        var shs = f.Years.Select(y => y[K.SharesDiluted]).Where(x => x is > 0).ToList();
        double? shareCagr = shs.Count >= 3 ? Stat.Cagr(shs[0], shs[^1], shs.Count - 1) : null;
        double? sMgmt = Avg(Rub("capitalAllocation"), Rub("management"), shareCagr is { } sc ? Stat.Map(sc, (-0.03, 100), (0, 60), (0.03, 0)) : null);
        double? sNews = J.Num(ctx["news"]?["score"]) is { } ns ? (Stat.Clamp(ns, -100, 100) + 100) / 2 : null;
        double? sRisk = Avg(m is { } mm ? Stat.Map(mm, (-2.22, 100), (-1.78, 0)) : null,
                            mdd is { } dd ? Stat.Map(dd, (0.10, 100), (0.60, 0)) : null,
                            vol is { } vv ? Stat.Map(vv, (0.15, 100), (0.60, 0)) : null);

        var subs = new (string key, double weight, double? score, string evidence)[]
        {
            ("profitabilityVsHurdle", 20, sProfit, $"5y median {metric} {medRet:P1} vs RR {rr:P1} (spread {spreadPts:F1} pts), CV {cv?.ToString("F2") ?? "n/a"}"),
            ("valuationMarginOfSafety", 20, sValue, mos is { } mm2 ? $"base value {primaryBase:F2} vs price {price:F2}: margin of safety {mm2:P1}" : "no positive base value"),
            ("businessQualityMoat", 15, sQuality, $"{metric} > RR in {retAll.Count(x => x > rr)}/{retAll.Count} years; moat {J.Num(q?["moat"])?.ToString() ?? "n/a"}/5, runway {J.Num(q?["runway"])?.ToString() ?? "n/a"}/5"),
            ("financialStrength", 15, sFin, $"Piotroski {pf.Score?.ToString() ?? "n/a"}/9, Altman {z?.ToString("F2") ?? "n/a"} ({zone}), net debt/FCF {ndFcf?.ToString("F1") ?? "n/a"}"),
            ("growthReinvestment", 10, sGrowth, $"equity/share CAGR {epsCagr?.ToString("P1") ?? "n/a"}, revenue CAGR {revCagr?.ToString("P1") ?? "n/a"}, sustainable growth {baseApc * (1 - medPayout):P1}"),
            ("managementCapitalAllocation", 10, sMgmt, $"share count CAGR {shareCagr?.ToString("P1") ?? "n/a"}; capital allocation {J.Num(q?["capitalAllocation"])?.ToString() ?? "n/a"}/5, management {J.Num(q?["management"])?.ToString() ?? "n/a"}/5"),
            ("newsCatalystSentiment", 5, sNews, J.Num(ctx["news"]?["score"]) is { } nsv ? $"net classified news score {nsv:F0}" : "no news input"),
            ("riskForensic", 5, sRisk, $"Beneish M {m?.ToString("F2") ?? "n/a"}, max drawdown {mdd?.ToString("P0") ?? "n/a"}, volatility {vol?.ToString("P0") ?? "n/a"}"),
        };
        var avail = subs.Where(x => x.score.HasValue).ToList();
        double composite = avail.Sum(x => x.weight * x.score!.Value) / avail.Sum(x => x.weight);

        // --- Overrides
        // A red flag is a string, or {text, source, date} (the form thesis-sourced flags use, so each one is cited).
        var redFlags = new List<string>();
        foreach (var x in ctx["news"]?["redFlags"] as JsonArray ?? [])
        {
            if (x is not JsonObject rf) { redFlags.Add(x!.ToString()); continue; }
            string? src = J.Str(rf["source"]), date = J.Str(rf["date"]);
            var cite = string.Join(", ", new[] { src, date }.Where(c => !string.IsNullOrWhiteSpace(c)));
            if (string.IsNullOrWhiteSpace(src) || string.IsNullOrWhiteSpace(date))
                warnings.Add($"news.redFlags[{redFlags.Count}]: a red flag needs both source and date - cite it");
            redFlags.Add((J.Str(rf["text"]) ?? "(no text)") + (cite.Length > 0 ? $" ({cite})" : ""));
        }
        bool reviewed = J.Bool(ctx["overridesReviewed"], "overridesReviewed") ?? false;
        bool beneishFlag = m is > -1.78, distress = zone == "distress";
        if (beneishFlag) flags.Add($"BENEISH_FLAG: M = {m:F2} > -1.78 - manual review of accruals/receivables required");
        if (distress) flags.Add($"ALTMAN_DISTRESS: Z = {z:F2} < 1.81");
        foreach (var flag in redFlags) flags.Add($"RED_FLAG: {flag}");
        bool overrideActive = (beneishFlag || distress || redFlags.Count > 0) && !reviewed;
        if (overrideActive) composite = Math.Min(composite, 49);

        // --- Confidence
        var last5 = f.Years.TakeLast(Analytics.ReviewYears).ToList();
        double fieldCompleteness = last5.Average(y => K.Core.Count(k => y[k] is not null) / (double)K.Core.Length);
        double completeness = fieldCompleteness * Math.Min(1, f.Years.Count / 5.0) * (avail.Count / (double)subs.Length * 0.3 + 0.7);
        double stability = cv is { } c ? Stat.Clamp(1 - c, 0, 1) : 0.5;
        var nu = (J.Str(ctx["news"]?["uncertainty"]) ?? "medium").ToLowerInvariant();
        double newsCert = nu switch { "low" => 0.85, "high" => 0.30, "extreme" => 0.10, _ => 0.60 };
        double confidence = 100 * (completeness + stability + agreement + newsCert) / 4;
        if (!equityUsable) confidence = Math.Min(confidence, 54); // never better than Low when StockVal itself is unreliable
        var band = confidence >= 75 ? Bands[0] : confidence >= 55 ? Bands[1] : confidence >= 35 ? Bands[2] : Bands[3];

        // --- Rating
        var retLast2 = ret5.TakeLast(2).ToList();
        string? criticalGap = payout5.Count == 0 ? "payout is unknown (assumed 0, which inflates value)"
            : !f.IsFinancial && f.Years[^1][K.TotalDebt] is null ? "latest-year totalDebt is unknown" : null;
        bool valueTestFails = retLast2.Count == 2 && retLast2.All(x => x < rr);
        double? premium = primaryBase is > 0 ? price / primaryBase - 1 : null;
        var reasons = new List<string>();
        string rating;
        if (premium is { } pr && pr >= band.sellPremium) { rating = "SELL"; reasons.Add($"price {pr:P0} above base value (SELL threshold {band.sellPremium:P0} at {band.grade} confidence)"); }
        else if (valueTestFails) { rating = "SELL"; reasons.Add($"{metric} below RR for 2 consecutive years: McNiven's value test fails"); }
        else if ((distress || redFlags.Count > 0) && !reviewed) { rating = "SELL"; reasons.Add("distress or red-flag override is active (set overridesReviewed after human review)"); }
        else if (composite >= 70 && mos is { } mo2 && mo2 >= band.buyDiscount && !overrideActive && criticalGap is not null)
        { rating = "HOLD"; reasons.Add($"would qualify for BUY, but {criticalGap} - fill the data and re-run"); }
        else if (composite >= 70 && mos is { } mo2b && mo2b >= band.buyDiscount && !overrideActive)
        { rating = "BUY"; reasons.Add($"score {composite:F0} >= 70 and discount {mo2b:P0} >= required {band.buyDiscount:P0} at {band.grade} confidence"); }
        else
        {
            rating = "HOLD";
            if (composite < 70) reasons.Add($"score {composite:F0} < 70");
            if (mos is { } mo3 && mo3 < band.buyDiscount) reasons.Add(double.IsPositiveInfinity(band.buyDiscount) ? "Very Low confidence: watchlist only, no BUY" : $"discount {mo3:P0} < required {band.buyDiscount:P0}");
            if (overrideActive) reasons.Add("forensic override caps the score at 49 pending review");
        }
        string community = primaryBase is > 0 ? (price < primaryBase * 0.85 ? "BUY" : price > primaryBase * 1.15 ? "REDUCE" : "HOLD") : "n/a";

        var hist = new JsonArray();
        for (int i = Math.Max(0, f.Years.Count - 10); i < f.Years.Count; i++)
        {
            var y = f.Years[i]; var mt = pm[i];
            hist.Add(new JsonObject
            {
                ["fy"] = y.Fy, ["nroe"] = Out.R(mt.Nroe), ["payout"] = Out.R(mt.Payout), ["equityPerShare"] = Out.R(mt.EquityPerShare, 2),
                ["roic"] = Out.R(mt.Roic), ["debtToEquity"] = Out.R(mt.DebtToEquity), ["interestCover"] = Out.R(mt.InterestCover, 1),
                ["fcf"] = mt.Fcf, ["grossMargin"] = Out.R(mt.GrossMargin), ["operatingMargin"] = Out.R(mt.OperatingMargin),
                ["revenue"] = y[K.Revenue], ["netIncome"] = y[K.NetIncome], ["unusualItems"] = y[K.UnusualItems],
            });
        }

        var res = new JsonObject
        {
            ["ticker"] = f.Ticker, ["name"] = f.Name, ["asOf"] = asOf.ToString("yyyy-MM-dd"), ["price"] = price,
            ["latestFiscalYearEnd"] = f.Years[^1].End?.ToString("yyyy-MM-dd"), ["dataSource"] = f.Source, ["dataFetchedAt"] = f.FetchedAt,
            ["rating"] = rating, ["ratingReasons"] = new JsonArray(reasons.Select(r => (JsonNode?)r).ToArray()),
            ["communityBandRating"] = community,
            ["score"] = Out.R(composite, 1),
            ["confidence"] = new JsonObject
            {
                ["value"] = Out.R(confidence, 1), ["grade"] = band.grade,
                ["requiredDiscountForBuy"] = double.IsPositiveInfinity(band.buyDiscount) ? null : band.buyDiscount,
                ["premiumForSell"] = band.sellPremium,
                ["components"] = new JsonObject { ["dataCompleteness"] = Out.R(completeness), ["nroeStability"] = Out.R(stability), ["modelAgreement"] = Out.R(agreement), ["newsCertainty"] = newsCert },
                ["meaning"] = "confidence in model inputs, not the probability that the rating is right",
            },
            ["valuation"] = new JsonObject
            {
                ["method"] = equityUsable ? (capPs is null ? "none (equity/share unavailable)" : "StockVal (McNiven)") : capPs is null ? "none (equity unusable and ROIC fallback not computable)" : "ROIC-based StockVal fallback (equity unusable): E = invested capital/share, APC = ROIC, minus net debt/share",
                ["equityPerShare"] = Out.R(e, 2), ["rr"] = rr, ["payoutMedian"] = Out.R(medPayout), ["payoutIncludesBuybacks"] = inclBuybacks,
                ["returnsMetric"] = metric,
                ["nroeMedian5y"] = Out.R(Stat.Median(nroe5)), ["nroeLatest"] = Out.R(nroe5.Count > 0 ? nroe5[^1] : null), ["nroeCv"] = Out.R(Stat.Cv(nroe5)), ["nroeTrendPerYear"] = Out.R(Stat.Slope(nroe5)),
                ["scenarios"] = new JsonObject
                {
                    ["bear"] = new JsonObject { ["apc"] = Out.R(bearApc), ["rr"] = Out.R(rrBear), ["value"] = Out.R(vBear, 2), ["vsPrice"] = Out.R(vBear / price - 1) },
                    ["base"] = new JsonObject { ["apc"] = Out.R(baseApc), ["rr"] = Out.R(rr), ["value"] = Out.R(vBase, 2), ["vsPrice"] = Out.R(vBase / price - 1), ["apcSource"] = apcOverride is not null ? (apcUpward ? "user override (upward, user-confirmed)" : "user override") : lastS < med ? $"median haircut toward latest (falling {metric})" : $"5y median {metric}" },
                    ["bull"] = new JsonObject { ["apc"] = Out.R(bullApc), ["rr"] = Out.R(rrBull), ["value"] = Out.R(vBull, 2), ["vsPrice"] = Out.R(vBull / price - 1) },
                },
                ["baseValueUsed"] = Out.R(primaryBase, 2),
                ["upsidePct"] = Out.R(vBull / price - 1), ["baseGapPct"] = Out.R(primaryBase / price - 1), ["downsidePct"] = Out.R(vBear / price - 1),
                ["priceRiskDownsidePct"] = Out.R(mdd is { } d5 ? -d5 : null),
                ["marginOfSafety"] = Out.R(mos),
                ["impliedReturn"] = Out.R(implied), ["impliedReturnNote"] = impliedNote,
                ["rrSensitivity"] = sens,
            },
            ["crossChecks"] = new JsonObject
            {
                ["ownerEarningsDcf"] = Out.R(dcf, 2), ["dcfStartingGrowth"] = Out.R(sustG), ["fcfPerShare"] = Out.R(fcfPs, 2), ["fcfPerShare3yMedian"] = Out.R(fcfPs3, 2),
                ["fcfBasis"] = oe is null ? null : new JsonObject
                {
                    ["period"] = oe.Period, ["periodEnd"] = oe.End?.ToString("yyyy-MM-dd"), ["operatingCashFlow"] = oe.Cfo, ["capex"] = oe.Capex,
                    ["shareBasedCompensation"] = oe.Sbc, ["ownerEarnings"] = oe.Value,
                },
                ["reverseDcfImpliedGrowth"] = Out.R(impliedGrowth), ["multiplesValue"] = multiples,
            },
            ["subScores"] = new JsonArray(subs.Select(x => (JsonNode?)new JsonObject { ["name"] = x.key, ["weight"] = x.weight, ["score"] = Out.R(x.score, 1), ["evidence"] = x.evidence }).ToArray()),
            ["forensics"] = new JsonObject
            {
                ["piotroskiF"] = pf.Score, ["piotroskiSignalsTested"] = pf.Tested,
                ["piotroskiSignals"] = new JsonObject(pf.Signals.Select(kv => KeyValuePair.Create(kv.Key, (JsonNode?)(kv.Value is { } bv ? JsonValue.Create(bv) : null)))),
                ["altmanZ"] = Out.R(z, 2), ["altmanZone"] = zone,
                ["beneishM"] = Out.R(m, 2), ["beneishParts"] = new JsonObject(mParts.Select(kv => KeyValuePair.Create(kv.Key, (JsonNode?)Out.R(kv.Value, 3)))),
            },
            ["priceRisk"] = new JsonObject { ["annualVolatility"] = Out.R(vol), ["maxDrawdown"] = Out.R(mdd), ["observations"] = closes.Count, ["barsPerYear"] = ppy },
            ["history"] = hist,
            ["flags"] = new JsonArray(flags.Select(x => (JsonNode?)x).ToArray()),
            ["warnings"] = new JsonArray(warnings.Concat(f.Notes).Select(x => (JsonNode?)x).ToArray()),
            ["disclaimer"] = "Educational model output, not financial advice. Values are conditional on APC and RR assumptions and are highly sensitive to RR.",
        };
        if (f.Amendments.Count > 0) res.Insert(res.IndexOf("dataFetchedAt") + 1, "amendments", Amendments.ToJson(f));
        return res;
    }

    // Deprecated: ctx.unusualItems { "2023": 1.2e9, ... } after-tax, positive = gain to remove from earnings. Still applied;
    // <T>.amendments.json (with source and date) is the way to record unusual items, and wins over this.
    static void ApplyUnusualItems(Fundamentals f, JsonNode? n)
    {
        if (n is not JsonObject o) return;
        f.Notes.Add("context.unusualItems is deprecated: record unusual items in <T>.amendments.json with source and date");
        foreach (var kv in o)
        {
            var yr = f.Years.FirstOrDefault(y => y.Fy == kv.Key);
            if (yr is null) f.Notes.Add($"unusualItems key '{kv.Key}' matches no fiscal year (valid keys: {string.Join(", ", f.Years.Select(y => y.Fy))}) - ignored");
            else if (J.Num(kv.Value) is { } v) yr[K.UnusualItems] = v;
            else f.Notes.Add($"unusualItems['{kv.Key}'] = '{kv.Value}' is not a number - ignored");
        }
    }
}

// ---------------------------------------------------------------------------------------------
// screen: hard gates + ranking over many fundamentals files
// ---------------------------------------------------------------------------------------------

static class Screen
{
    public static void Run(Args a)
    {
        // Sort directory listings: readdir order differs between file systems, and ties in the ranking must not depend on it.
        // <T>.amendments.json files beside the fundamentals are not fundamentals.
        var files = a.Positional.SelectMany(p => Directory.Exists(p)
            ? Directory.GetFiles(p, "*.json").Where(f => !Amendments.IsAmendmentsFile(f)).OrderBy(f => f, StringComparer.Ordinal).ToArray() : [p]).ToList();
        if (files.Count == 0) throw new UsageException("screen: at least one fundamentals file or directory required");
        var prices = Prices.Latest(J.LoadOpt(a.Str("prices") ?? throw new UsageException("--prices required (save Alpaca get_stock_snapshot output)")));
        bool rrGiven = a.Num("rr") is not null;
        double rrDefault = a.Num("rr") ?? 0.10, bandPct = a.Num("band") ?? 0.15;
        JsonObject? rrOverrides = null; // {"TICKER": 0.14}
        if (a.Str("rr-overrides") is { } rrPath)
            rrOverrides = J.LoadOpt(rrPath) as JsonObject
                ?? throw new UsageException($"--rr-overrides: {rrPath} must be a JSON object of ticker to required return, e.g. {{\"KO\": 0.12}}");
        var asOf = a.Str("asof") is { } s ? J.UtcDate(s) : DateTime.UtcNow.Date;
        var (amendOff, amendArg) = Amendments.Option(a);
        // One --amendments file serves only the fundamentals with its ticker; a directory or the default pairs files by name.
        var amendFile = amendArg is not null && !Directory.Exists(amendArg) ? Amendments.Load(amendArg) : null;

        var rows = new List<JsonObject>();
        foreach (var file in files)
        {
            Fundamentals f;
            try { f = Fundamentals.Load(file); } catch (Exception ex) { rows.Add(new JsonObject { ["file"] = file, ["status"] = "error", ["reasons"] = new JsonArray(ex.Message) }); continue; }
            var doc = amendOff ? null : amendFile is not null ? (Amendments.For(amendFile, f) ? amendFile : null)
                : Amendments.PathFor(file, f.Ticker, amendArg) is { } ap ? Amendments.Load(ap) : null;
            if (doc is not null)
            {
                try { Amendments.Apply(f, doc); }
                catch (RefusalException ex) { rows.Add(new JsonObject { ["ticker"] = f.Ticker, ["file"] = file, ["status"] = "error", ["reasons"] = new JsonArray(ex.Message) }); continue; }
            }
            var rr = J.Num(rrOverrides?[f.Ticker]) ?? rrDefault;
            rows.Add(Evaluate1(f, prices.TryGetValue(f.Ticker, out var p) ? p : null, rr, bandPct, asOf));
        }

        // Rank: (spread x margin of safety) for shortlist; Greenblatt combined rank as tie-break.
        var scored = rows.Where(r => r["status"]?.ToString() is "shortlist" or "watchlist").ToList();
        var eyRank = scored.OrderByDescending(r => J.Num(r["earningsYield"]) ?? double.MinValue).Select((r, i) => (r, i)).ToDictionary(x => x.r, x => x.i);
        var rocRank = scored.OrderByDescending(r => J.Num(r["returnOnCapital"]) ?? double.MinValue).Select((r, i) => (r, i)).ToDictionary(x => x.r, x => x.i);
        foreach (var r in scored) r["greenblattRank"] = eyRank[r] + rocRank[r] + 2;
        var ordered = rows
            .OrderBy(r => r["status"]?.ToString() switch { "shortlist" => 0, "watchlist" => 1, "rejected" => 2, "out-of-method" => 3, "stale" => 4, _ => 5 })
            .ThenByDescending(r => J.Num(r["rankKey"]) ?? double.MinValue)
            .ThenBy(r => J.Num(r["greenblattRank"]) ?? double.MaxValue)
            .ThenBy(r => r["ticker"]?.ToString(), StringComparer.Ordinal).ToList();

        Out.Write(new JsonObject
        {
            ["asOf"] = asOf.ToString("yyyy-MM-dd"), ["rrDefault"] = rrDefault, ["priceBand"] = bandPct,
            ["notes"] = rrGiven ? new JsonArray() : new JsonArray("rr not supplied: defaulted to 10% (plugin fallback, below McNiven's 12-16% range)"),
            ["counts"] = new JsonObject
            {
                ["screened"] = rows.Count, ["shortlist"] = rows.Count(r => r["status"]?.ToString() == "shortlist"),
                ["watchlist"] = rows.Count(r => r["status"]?.ToString() == "watchlist"), ["rejected"] = rows.Count(r => r["status"]?.ToString() == "rejected"),
                ["outOfMethod"] = rows.Count(r => r["status"]?.ToString() == "out-of-method"),
                ["stale"] = rows.Count(r => r["status"]?.ToString() == "stale"),
            },
            ["results"] = new JsonArray(ordered.Select(r => (JsonNode?)r).ToArray()),
            ["disclaimer"] = "Screen output is a research shortlist, not a recommendation. Gate thresholds other than NROE > RR are mainstream fallbacks, not McNiven's own rules.",
        });
    }

    static JsonObject Evaluate1(Fundamentals f, double? price, double rr, double band, DateTime asOf)
    {
        var fails = new List<string>(); var warns = new List<string>();
        var row = new JsonObject { ["ticker"] = f.Ticker, ["name"] = f.Name, ["rr"] = rr, ["price"] = price };
        if (f.Amendments.Count > 0)
        {
            row["amendments"] = Amendments.ToJson(f);
            warns.Add(Amendments.Warning(f));
        }
        warns.AddRange(Analytics.ShareCountWarnings(f));
        var (scopeReasons, scopeWarning) = Analytics.MethodScope(f);
        if (scopeWarning is not null) warns.Add(scopeWarning);
        if (scopeReasons.Count > 0)
        {
            // Outside StockVal's scope: not a gate failure, so neither rejected nor ranked - and never rated.
            row["status"] = "out-of-method";
            row["reasons"] = new JsonArray(scopeReasons.Select(x => (JsonNode?)x).ToArray());
            row["warnings"] = new JsonArray(warns.Select(x => (JsonNode?)x).ToArray());
            return row;
        }
        // The same 15-month rule as evaluate: stale fundamentals are neither ranked nor rejected on their merits.
        var lastEnd = f.Years[^1].End;
        var staleReason = lastEnd is null ? "latest fiscal year has no end date, so staleness cannot be checked; add 'end' (yyyy-MM-dd) to each year"
            : (asOf - lastEnd.Value).TotalDays > 456 ? $"latest fiscal year ends {lastEnd:yyyy-MM-dd}, more than 15 months before {asOf:yyyy-MM-dd}; refresh fundamentals"
            : null;
        if (staleReason is not null)
        {
            row["status"] = "stale";
            row["reasons"] = new JsonArray(staleReason);
            row["warnings"] = new JsonArray(warns.Select(x => (JsonNode?)x).ToArray());
            return row;
        }

        var pm = Analytics.PerYear(f, true);
        bool roicMode = Analytics.RoicMode(f);
        var series = Analytics.Last(pm.Select(m => roicMode ? m.Roic : m.Nroe), Analytics.ReviewYears);
        var ly = f.Years[^1];
        row["metricUsed"] = roicMode ? "ROIC (fallback: equity too small/negative for NROE)" : "NROE";
        if (series.Count < 3) { row["status"] = "rejected"; row["reasons"] = new JsonArray($"cannot compute {(roicMode ? "ROIC" : "NROE")} for 3+ years"); return row; }

        var med = Stat.Median(series)!.Value; var cv = Stat.Cv(series); var above = series.Count(x => x > rr);
        row["medianReturn5y"] = Out.R(med); row["cv"] = Out.R(cv); row["yearsAboveRr"] = $"{above}/{series.Count}";
        if (med <= rr) fails.Add($"value creation: median {med:P1} <= RR {rr:P1}");
        if (above < series.Count - 1) fails.Add($"persistence: above RR in only {above}/{series.Count} years");
        if (cv is > 0.35) fails.Add($"persistence: CV {cv:F2} > 0.35");
        if (roicMode) warns.Add("equity/assets <= 10% or negative: StockVal unreliable, ROIC fallback used");
        else if (med > 0.60) warns.Add($"median NROE {med:P0} is inflated by a shrunken equity base (buybacks/intangibles): StockVal will overstate value - check ROIC and cross-checks");

        var pf = Forensic.F(f);
        row["piotroskiF"] = pf.Score;
        if (pf.Score is null) warns.Add($"Piotroski not computable ({pf.Tested}/9 signals testable): strength gate not tested");
        if (f.IsFinancial) { if (pf.Score is < 7) warns.Add($"Piotroski F {pf.Score} (not gated: several signals do not apply to financials)"); }
        else if (pf.Score is <= 3) fails.Add($"Piotroski F {pf.Score} <= 3"); else if (pf.Score is < 7) warns.Add($"Piotroski F {pf.Score} < 7");
        if (price is { } px)
        {
            var (z, zone, zNote) = Forensic.AltmanZ(f, px);
            if (z is null && !f.IsFinancial) warns.Add($"Altman Z not tested: {zNote}");
            row["altmanZ"] = Out.R(z, 2);
            if (zone == "distress") fails.Add($"Altman Z {z:F2} < 1.81 (distress)"); else if (zone == "grey") warns.Add($"Altman Z {z:F2} in grey zone");
        }
        var (m, _, mNote) = Forensic.BeneishM(f);
        row["beneishM"] = Out.R(m, 2);
        if (m is null) warns.Add($"Beneish M not tested: {mNote}");
        if (m is > -1.78) warns.Add($"Beneish M {m:F2} > -1.78: manual review");

        var fcf = pm[^1].Fcf; var netDebt = (ly[K.TotalDebt] ?? 0) - (ly[K.Cash] ?? 0);
        if (!f.IsFinancial && (fcf is null || ly[K.TotalDebt] is null))
            warns.Add($"leverage gate not tested: {(fcf is null ? "FCF unavailable (cfo or capex missing)" : "totalDebt missing")}");
        else if (!f.IsFinancial)
        {
            if (fcf is > 0) { row["netDebtToFcf"] = Out.R(netDebt / fcf.Value, 2); if (netDebt / fcf.Value >= 3) fails.Add($"leverage: net debt/FCF {netDebt / fcf.Value:F1} >= 3"); }
            else if (netDebt > 0) fails.Add("leverage: net debt with non-positive FCF");
        }

        // Base StockVal (same base-APC rule as evaluate).
        var payoutYears = Analytics.Last(pm.Select(x => x.Payout), Analytics.ReviewYears);
        var payout = Stat.Median(payoutYears) ?? 0;
        if (payoutYears.Count == 0) warns.Add("no dividend/buyback data: payout assumed 0, which inflates StockVal");
        var latest = series[^1]; var baseApc = latest < med ? (med + latest) / 2 : med;
        double? value = null;
        var shares = Analytics.SharesForValuation(f);
        if (!roicMode && Analytics.EquityPerShare(f) is { } e) value = Analytics.StockVal(e, baseApc, rr, payout);
        else if (roicMode && shares is > 0)
        {
            var icps = ((ly[K.Equity] ?? 0) + (ly[K.TotalDebt] ?? 0) - (ly[K.Cash] ?? 0)) / shares.Value;
            if (icps > 0) value = Analytics.StockVal(icps, baseApc, rr, payout) - netDebt / shares.Value;
        }
        row["stockVal"] = Out.R(value, 2);
        double? gap = value is > 0 && price is { } p2 ? (value - p2) / value : null;
        row["marginOfSafety"] = Out.R(gap);

        // Greenblatt inputs.
        if (ly[K.OperatingIncome] is { } ebit && price is { } p3 && shares is > 0)
        {
            var ev = p3 * shares.Value + netDebt;
            row["earningsYield"] = ev > 0 ? Out.R(ebit / ev) : null;
            var nwc = (ly[K.CurrentAssets] ?? 0) - (ly[K.CurrentLiabilities] ?? 0) - (ly[K.Cash] ?? 0);
            var cap = Math.Max(0, nwc) + (ly[K.Ppe] ?? 0);
            row["returnOnCapital"] = cap > 0 ? Out.R(ebit / cap) : null;
        }

        string status;
        if (fails.Count > 0) status = "rejected";
        else if (price is null) { status = "watchlist"; warns.Add("no price supplied"); }
        else if (value is not > 0) { status = "watchlist"; warns.Add("no positive StockVal value (missing equity/shares or negative returns): price gate not tested"); }
        else if (gap is { } g && g >= band) status = "shortlist";
        else { status = "watchlist"; warns.Add($"quality passes but price is not {band:P0} below value"); }
        row["status"] = status;
        row["rankKey"] = Out.R((med - rr) * Math.Max(gap ?? 0, status == "shortlist" ? 0.01 : 0.0) + (status == "watchlist" ? (med - rr) : 0), 6);
        row["reasons"] = new JsonArray(fails.Select(x => (JsonNode?)x).ToArray());
        row["warnings"] = new JsonArray(warns.Select(x => (JsonNode?)x).ToArray());
        return row;
    }
}

// ---------------------------------------------------------------------------------------------
// retro: checks recorded predictions against what happened (prices from bars, fundamentals from newer files)
// ---------------------------------------------------------------------------------------------

/// <summary>
/// Reads prediction records (shared/templates/prediction.example.json) and measures each against the bars and, for
/// fundamentals claims, a newer fundamentals file (amendments applied as in evaluate). Mechanical verdicts only: text claims
/// are left to the agent as JUDGE. Measures past calls; it never recommends anything.
/// </summary>
static class Retro
{
    static readonly string[] Ops = ["ge", "gt", "le", "lt", "eq"];
    static readonly string[] PriceMetrics = ["price", "totalReturn", "excessReturn"];
    static readonly string[] Verdicts = ["SUPPORTED", "REJECTED", "PENDING", "INCONCLUSIVE", "JUDGE"];
    static readonly string[] Tests = ["touch", "at"];
    const int MaxStaleDays = 7; // a deciding close older than this before the deadline cannot decide (weekly bars stay within it)

    /// <param name="Test">touch or at for price, totalReturn and excessReturn; null for fundamentals and text claims.</param>
    sealed record Claim(string Id, string Text, string? Metric, string? Op, double? Target, DateTime? By, string? Test)
    {
        public bool IsJudge => Metric is null or "text";
    }

    // A price target reached is a hit (touch); returns, excess returns and every le/lt claim ("stays below", "underperforms")
    // are judged at the deadline (at), so a mid-horizon blip does not count.
    static string DefaultTest(string metric, string op) => metric == "price" && op is ("ge" or "gt") ? "touch" : "at";

    sealed record Prediction(string File, string Id, string Ticker, string? Action, string? Kind, DateTime MadeAt, DateTime? ReviewBy,
        double PriceAtCall, string? Benchmark, double? BenchmarkAtCall, List<Claim> Claims);

    sealed record Verdict(string Name, double? Value, DateTime? Date, string? Note);

    public static void Run(Args a)
    {
        var files = a.Positional.SelectMany(p => Directory.Exists(p) ? Directory.GetFiles(p, "*.json").OrderBy(f => f, StringComparer.Ordinal).ToArray() : [p]).ToList();
        if (files.Count == 0) throw new UsageException("retro: at least one prediction file or directory required");
        if (a.All("bars").Count == 0) throw new UsageException("--bars required (`valuekit bars` output or saved Alpaca get_stock_bars data)");
        var asOf = a.Str("asof") is { } s ? J.UtcDate(s).Date : DateTime.UtcNow.Date;
        double rr = a.Num("rr") ?? 0.10;
        var fundDir = a.Str("fundamentals");
        if (fundDir is not null && !Directory.Exists(fundDir)) throw new UsageException($"--fundamentals: '{fundDir}' is not a directory");
        var amend = Amendments.Option(a);
        var preds = files.Select(Load).ToList();
        var bars = Prices.Bars(a.All("bars").Select(p => JsonNode.Parse(File.ReadAllText(p))).ToArray());

        var notes = new List<string>
        {
            "price-only returns: dividends are not included (totalReturn = priceNow / priceAtCall - 1)",
            "prices are the last close on or before each date in the supplied bars; bars without timestamps are ignored",
            "maxDrawdown runs from priceAtCall through every close since madeAt",
            "reviewStatus: not-yet before reviewBy, due up to 30 days after it, overdue later",
            "claims without a mechanical metric get verdict JUDGE: the agent judges them, citing evidence",
            "test touch: met at any close from madeAt to min(by, asOf), the first such close is the evidence; "
            + "test at: the value at the last close on or before by, decided only once by has passed (PENDING before); "
            + "default touch for price ge/gt, at for everything else",
            "fundamentals claims use the latest fiscal year ending after madeAt and on or before by (fiscal-year end, not filing date)",
        };
        var funds = new Dictionary<string, (Fundamentals? f, string path, string? error)>(StringComparer.Ordinal);
        var outPreds = new JsonArray();
        var counted = new List<(string action, Dictionary<string, int> counts)>();
        foreach (var p in preds)
        {
            var (o, counts) = One(p, bars, asOf, rr, fundDir, amend, funds, notes);
            outPreds.Add(o);
            counted.Add((p.Action ?? "UNSPECIFIED", counts));
        }

        JsonObject Tally(IEnumerable<Dictionary<string, int>> cs, int predictions)
        {
            var o = new JsonObject { ["predictions"] = predictions };
            var list = cs.ToList();
            foreach (var v in Verdicts) o[v.ToLowerInvariant()] = list.Sum(c => c[v]);
            int sup = list.Sum(c => c["SUPPORTED"]), rej = list.Sum(c => c["REJECTED"]);
            o["hitRate"] = sup + rej > 0 ? Out.R((double)sup / (sup + rej)) : null;
            return o;
        }
        var totals = Tally(counted.Select(c => c.counts), counted.Count);
        totals["byAction"] = new JsonObject(counted.Select(c => c.action).Distinct().OrderBy(x => x, StringComparer.Ordinal)
            .Select(act => KeyValuePair.Create(act, (JsonNode?)Tally(counted.Where(c => c.action == act).Select(c => c.counts), counted.Count(c => c.action == act)))));

        Out.Write(new JsonObject
        {
            ["asOf"] = asOf.ToString("yyyy-MM-dd"),
            ["predictions"] = outPreds,
            ["totals"] = totals,
            ["notes"] = new JsonArray(notes.Select(x => (JsonNode?)x).ToArray()),
            ["disclaimer"] = "A measurement of past calls for learning, not advice. hitRate = supported / (supported + rejected) mechanical claims.",
        });
    }

    static (JsonObject, Dictionary<string, int>) One(Prediction p, Dictionary<string, List<(DateTime t, double c)>> bars, DateTime asOf, double rr,
        string? fundDir, (bool off, string? arg) amend, Dictionary<string, (Fundamentals? f, string path, string? error)> funds, List<string> notes)
    {
        var series = Dated(bars, p.Ticker);
        if (series.Count == 0) notes.Add($"{p.Id}: no dated bars for {p.Ticker} - price and return claims are INCONCLUSIVE");
        var now = At(series, asOf);
        double? totalReturn = now is { } n ? n.c / p.PriceAtCall - 1 : null;
        List<(DateTime t, double c)> bench = [];
        if (p.Benchmark is not null && p.BenchmarkAtCall is not null)
        {
            bench = Dated(bars, p.Benchmark);
            if (bench.Count == 0) notes.Add($"{p.Id}: no dated bars for benchmark {p.Benchmark} - excess return is INCONCLUSIVE");
        }
        else if (p.Benchmark is not null || p.BenchmarkAtCall is not null)
            notes.Add($"{p.Id}: excess return needs both benchmark and benchmarkAtCall");
        var benchNow = At(bench, asOf);
        double? benchReturn = benchNow is { } b ? b.c / p.BenchmarkAtCall!.Value - 1 : null;
        double? excess = totalReturn is { } tr && benchReturn is { } br ? tr - br : null;
        var window = series.Where(x => x.t >= p.MadeAt && x.t <= asOf).ToList();
        double? mdd = window.Count > 0 ? Prices.MaxDrawdown([p.PriceAtCall, .. window.Select(x => x.c)]) : null;
        JsonObject? Close((DateTime t, double c)? x) => x is { } v ? new JsonObject { ["value"] = v.c, ["date"] = v.t.ToString("yyyy-MM-dd") } : null;
        (DateTime t, double c)? best = window.Count > 0 ? window.Aggregate((x, y) => y.c > x.c ? y : x) : null;
        (DateTime t, double c)? worst = window.Count > 0 ? window.Aggregate((x, y) => y.c < x.c ? y : x) : null;
        var reviewStatus = p.ReviewBy is not { } rb ? "none" : asOf < rb ? "not-yet" : (asOf - rb).TotalDays <= 30 ? "due" : "overdue";

        var counts = Verdicts.ToDictionary(v => v, _ => 0);
        var claims = new JsonArray();
        foreach (var c in p.Claims)
        {
            double? target = c.Target ?? (c.Metric == "nroe" && !c.IsJudge ? rr : null);
            var by = c.By ?? p.ReviewBy;
            if (by is null && !c.IsJudge) notes.Add($"{p.Id} {c.Id}: no by and no reviewBy - the claim can never be REJECTED; record reviewBy");
            var v = c.IsJudge ? new Verdict("JUDGE", null, null, "no mechanical metric: judge with cited evidence")
                : PriceMetrics.Contains(c.Metric) ? PriceClaim(p, c.Metric!, c.Op!, target!.Value, c.Test!, by, asOf, series, bench)
                : FundamentalsClaim(p, c.Metric!, c.Op!, target!.Value, by, asOf, fundDir, amend, funds, notes);
            if (c.Target is null && target is not null) v = v with { Note = $"target defaulted to rr {target}; " + v.Note };
            counts[v.Name]++;
            claims.Add(new JsonObject
            {
                ["id"] = c.Id, ["text"] = c.Text, ["metric"] = c.Metric, ["op"] = c.Op, ["target"] = target,
                ["by"] = by?.ToString("yyyy-MM-dd"), ["test"] = c.Test, ["verdict"] = v.Name,
                ["evidence"] = new JsonObject { ["value"] = v.Value, ["date"] = v.Date?.ToString("yyyy-MM-dd"), ["note"] = v.Note },
            });
        }
        var o = new JsonObject
        {
            ["id"] = p.Id, ["ticker"] = p.Ticker, ["action"] = p.Action, ["kind"] = p.Kind, ["file"] = p.File,
            ["madeAt"] = p.MadeAt.ToString("yyyy-MM-dd"), ["reviewBy"] = p.ReviewBy?.ToString("yyyy-MM-dd"), ["reviewStatus"] = reviewStatus,
            ["daysElapsed"] = (int)(asOf - p.MadeAt).TotalDays,
            ["priceAtCall"] = p.PriceAtCall, ["priceNow"] = now?.c, ["priceNowDate"] = now?.t.ToString("yyyy-MM-dd"), ["totalReturn"] = Out.R(totalReturn),
            ["benchmark"] = p.Benchmark, ["benchmarkAtCall"] = p.BenchmarkAtCall, ["benchmarkNow"] = benchNow?.c,
            ["benchmarkReturn"] = Out.R(benchReturn), ["excessReturn"] = Out.R(excess),
            ["maxDrawdown"] = Out.R(mdd), ["bestClose"] = Close(best), ["worstClose"] = Close(worst),
            ["claims"] = claims,
            ["summary"] = new JsonObject(Verdicts.Select(x => KeyValuePair.Create(x.ToLowerInvariant(), (JsonNode?)counts[x]))),
        };
        return (o, counts);
    }

    static bool Met(double v, string op, double target) => op switch
    {
        "ge" => v >= target, "gt" => v > target, "le" => v <= target, "lt" => v < target,
        _ => Math.Abs(v - target) <= 1e-9 * Math.Max(1, Math.Abs(target)),
    };

    // Price and returns over [madeAt, min(by, asOf)]. touch: met at any close (the first such close is the evidence).
    // at: the value at the last close on or before by, decided only once by has passed.
    static Verdict PriceClaim(Prediction p, string metric, string op, double target, string test, DateTime? by, DateTime asOf,
        List<(DateTime t, double c)> series, List<(DateTime t, double c)> bench)
    {
        if (series.Count == 0) return new("INCONCLUSIVE", null, null, $"no dated bars for {p.Ticker}");
        if (metric == "excessReturn" && bench.Count == 0)
            return new("INCONCLUSIVE", null, null, p.Benchmark is null || p.BenchmarkAtCall is null ? "no benchmark and benchmarkAtCall in the prediction" : $"no dated bars for benchmark {p.Benchmark}");
        bool passed = by is { } b0 && b0 < asOf;
        var end = passed ? by!.Value : asOf;
        double? Value(DateTime t, double c) => metric switch
        {
            "price" => c,
            "totalReturn" => c / p.PriceAtCall - 1,
            _ => At(bench, t) is { } bc ? (c / p.PriceAtCall - 1) - (bc.c / p.BenchmarkAtCall!.Value - 1) : null,
        };
        double Shown(double v) => metric == "price" ? v : Out.R(v)!.Value;

        if (test == "at")
        {
            if (At(series, end) is not { } x || x.t < p.MadeAt)
                return passed ? new("INCONCLUSIVE", null, null, $"no bars for {p.Ticker} between madeAt and {by:yyyy-MM-dd}")
                    : new("PENDING", null, null, "at-deadline test: no close since madeAt yet");
            if (Value(x.t, x.c) is not { } av) return new("INCONCLUSIVE", null, null, $"no {p.Benchmark} close on or before {x.t:yyyy-MM-dd}");
            if (!passed)
                return new("PENDING", Shown(av), x.t, by is { } b1 ? $"at-deadline test: latest close; decided at the last close on or before {b1:yyyy-MM-dd}"
                    : "at-deadline test with no by and no reviewBy: stays PENDING");
            return Stale(Shown(av), x.t, by!.Value)
                ?? new(Met(av, op, target) ? "SUPPORTED" : "REJECTED", Shown(av), x.t, $"at-deadline test: value at the last close on or before {by:yyyy-MM-dd}");
        }

        (double v, DateTime t)? lastSeen = null;
        foreach (var (t, c) in series)
        {
            if (t < p.MadeAt || t > end) continue;
            if (Value(t, c) is not { } val) continue;
            if (Met(val, op, target)) return new("SUPPORTED", Shown(val), t, $"touch test: first close meeting {metric} {op} {target}");
            lastSeen = (Shown(val), t);
        }
        if (passed)
            return lastSeen is { } ls ? Stale(ls.v, ls.t, by!.Value) ?? new("REJECTED", ls.v, ls.t, $"touch test: never met by {by:yyyy-MM-dd}; value at the last close on or before it")
                : new("INCONCLUSIVE", null, null, $"no bars for {p.Ticker} between madeAt and {by:yyyy-MM-dd}");
        return new("PENDING", lastSeen?.v, lastSeen?.t, "touch test: not met yet; latest close");
    }

    // INCONCLUSIVE when the close that would decide a claim is too old for the decision date (bars that end early).
    static Verdict? Stale(double value, DateTime t, DateTime decided) =>
        (decided.Date - t.Date).TotalDays > MaxStaleDays
            ? new("INCONCLUSIVE", value, t, $"latest close {t:yyyy-MM-dd} is more than {MaxStaleDays} days before {decided:yyyy-MM-dd}: bars too old to decide")
            : null;

    // Fundamentals field or nroe: the latest fiscal year ending after madeAt (and by `by`) in --fundamentals/<T>.fundamentals.json.
    // Point in time by fiscal-year end (not filing date), so the touch/at test does not apply.
    static Verdict FundamentalsClaim(Prediction p, string metric, string op, double target, DateTime? by, DateTime asOf, string? fundDir,
        (bool off, string? arg) amend, Dictionary<string, (Fundamentals? f, string path, string? error)> funds, List<string> notes)
    {
        if (fundDir is null) return new("INCONCLUSIVE", null, null, "no --fundamentals directory given");
        if (!funds.TryGetValue(p.Ticker, out var fe))
        {
            var path = Path.Combine(fundDir, $"{p.Ticker}.fundamentals.json");
            if (!File.Exists(path)) fe = (null, path, $"{path} not found");
            else
            {
                try
                {
                    var f = Fundamentals.Load(path);
                    if (!amend.off && Amendments.PathFor(path, f.Ticker, amend.arg) is { } ap)
                    {
                        var doc = Amendments.Load(ap);
                        if (amend.arg is null || Directory.Exists(amend.arg) || Amendments.For(doc, f)) Amendments.Apply(f, doc);
                    }
                    if (f.Amendments.Count > 0) notes.Add($"{path}: {Amendments.Warning(f)}");
                    fe = (f, path, null);
                }
                catch (Exception ex) when (ex is not UsageException) { fe = (null, path, ex is RefusalException ? ex.Message : $"{path}: {Kit.Describe(ex)}"); }
            }
            funds[p.Ticker] = fe;
        }
        if (fe.f is not { } fd) return new("INCONCLUSIVE", null, null, fe.error);
        bool passed = by is { } b0 && b0 < asOf;
        int idx = fd.Years.FindLastIndex(y => y.End is { } e && e > p.MadeAt && (by is null || e <= by));
        if (idx < 0)
            return passed ? new("INCONCLUSIVE", null, null, $"no fiscal year ending after {p.MadeAt:yyyy-MM-dd} and by {by:yyyy-MM-dd} in {fe.path}")
                : new("PENDING", null, null, $"no fiscal year ending after {p.MadeAt:yyyy-MM-dd} in {fe.path} yet");
        var yr = fd.Years[idx];
        double? value = metric == "nroe" ? Out.R(Analytics.PerYear(fd, true)[idx].Nroe) : yr[metric];
        if (value is not { } val) return new("INCONCLUSIVE", null, yr.End, $"{metric} not available for FY{yr.Fy} in {fe.path}");
        var raw = metric == "nroe" ? Analytics.PerYear(fd, true)[idx].Nroe!.Value : val;
        var src = $"FY{yr.Fy} in {fe.path}";
        if (Met(raw, op, target)) return new("SUPPORTED", val, yr.End, src);
        return passed ? new("REJECTED", val, yr.End, src) : new("PENDING", val, yr.End, src + "; not met yet, a later fiscal year before the deadline may change it");
    }

    static List<(DateTime t, double c)> Dated(Dictionary<string, List<(DateTime t, double c)>> bars, string symbol) =>
        bars.TryGetValue(symbol, out var s) ? s.Where(x => x.t.Year > 1900).ToList() : [];

    static (DateTime t, double c)? At(List<(DateTime t, double c)> s, DateTime d)
    {
        (DateTime t, double c)? r = null;
        foreach (var x in s) { if (x.t > d) break; r = x; }
        return r;
    }

    static Prediction Load(string path)
    {
        JsonNode? n;
        try { n = JsonNode.Parse(File.ReadAllText(path)); }
        catch (JsonException ex) { throw new UsageException($"{path}: invalid JSON ({ex.Message})"); }
        if (n is not JsonObject o) throw new UsageException($"{path}: expected a prediction object (see shared/templates/prediction.example.json)");
        string Req(JsonObject x, string where, string k) => J.Str(x[k])?.Trim() is { Length: > 0 } v ? v : throw new UsageException($"{where}: \"{k}\" is required");
        string? Opt(JsonObject x, string k) => J.Str(x[k])?.Trim() is { Length: > 0 } v ? v : null;
        DateTime Day(string where, string k, string v) =>
            DateTime.TryParse(v, CultureInfo.InvariantCulture, DateTimeStyles.AdjustToUniversal | DateTimeStyles.AssumeUniversal, out var d) ? d.Date
            : throw new UsageException($"{where}: \"{k}\" '{v}' is not a date (use yyyy-MM-dd)");
        double? Positive(string k) => o[k] is null ? null
            : J.Num(o[k]) is { } v && double.IsFinite(v) && v > 0 ? v : throw new UsageException($"{path}: \"{k}\" must be a positive number");

        var id = Req(o, path, "id");
        var ticker = Req(o, path, "ticker").ToUpperInvariant();
        var madeAt = Day(path, "madeAt", Req(o, path, "madeAt"));
        var priceAtCall = Positive("priceAtCall") ?? throw new UsageException($"{path}: \"priceAtCall\" is required");
        var reviewBy = Opt(o, "reviewBy") is { } rbs ? Day(path, "reviewBy", rbs) : (DateTime?)null;
        if (o["claims"] is not JsonArray arr) throw new UsageException($"{path}: \"claims\" must be an array");
        var claims = new List<Claim>();
        for (int i = 0; i < arr.Count; i++)
        {
            var where = $"{path}: claims[{i}]";
            if (arr[i] is not JsonObject c) throw new UsageException($"{where} must be an object");
            var cid = Req(c, where, "id");
            where = $"{path}: claims[{i}] ({cid})";
            var text = Req(c, where, "text");
            var metric = Opt(c, "metric");
            var by = Opt(c, "by") is { } bys ? Day(where, "by", bys) : (DateTime?)null;
            if (metric is null or "text") { claims.Add(new Claim(cid, text, metric, null, null, by, null)); continue; }
            if (!PriceMetrics.Contains(metric) && metric != "nroe" && !K.All.Contains(metric))
                throw new UsageException($"{where}: \"metric\" '{metric}' is not price, totalReturn, excessReturn, nroe, a fundamentals field or text");
            var op = Opt(c, "op");
            if (op is null || !Ops.Contains(op)) throw new UsageException($"{where}: \"op\" must be ge, gt, le, lt or eq");
            double? target = c["target"] is null ? null : J.Num(c["target"]) ?? throw new UsageException($"{where}: \"target\" '{c["target"]}' is not a number");
            if (target is null && metric != "nroe") throw new UsageException($"{where}: \"target\" is required for metric {metric}");
            var test = Opt(c, "test");
            if (test is not null && !Tests.Contains(test)) throw new UsageException($"{where}: \"test\" must be touch or at");
            if (PriceMetrics.Contains(metric)) test ??= DefaultTest(metric, op);
            else if (test is not null)
                throw new UsageException($"{where}: \"test\" applies to price, totalReturn and excessReturn only (fundamentals claims use the fiscal year by the deadline)");
            claims.Add(new Claim(cid, text, metric, op, target, by, test));
        }
        return new Prediction(path, id, ticker, Opt(o, "action"), Opt(o, "kind"), madeAt, reviewBy, priceAtCall,
            Opt(o, "benchmark")?.ToUpperInvariant(), Positive("benchmarkAtCall"), claims);
    }
}

// ---------------------------------------------------------------------------------------------
// portfolio: diversification audit + band rebalancing proposal
// ---------------------------------------------------------------------------------------------

static class Portfolio
{
    // Spec: a holding in the speculation sleeve ("sleeve": "speculative"): an out-of-method name held on a thesis, not on a
    // StockVal rating. It is capped by the sleeve rules instead of taking part in targetN, tilts and the SELL-rated limit.
    sealed record Holding(string Symbol, double Qty, double Mv, double? CostBasis, string Sector, string Industry, string? Rating, double? Score, bool Spec)
    {
        public double Cost => CostBasis ?? Mv; // at-cost caps fall back to market value (with a warning) when the cost is unknown
    }

    public static void Run(Args a)
    {
        if (a.Positional.Count == 0) throw new UsageException("portfolio: portfolio.json required");
        var doc = JsonNode.Parse(File.ReadAllText(a.Positional[0]))!;
        var bars = Prices.Bars(a.All("bars").Select(p => JsonNode.Parse(File.ReadAllText(p))).ToArray());
        Out.Write(Compute(doc, bars));
    }

    public static JsonObject Compute(JsonNode doc, Dictionary<string, List<(DateTime t, double c)>> bars)
    {
        var st = doc["settings"];
        int targetN = J.Int(st?["targetN"]) ?? 50;
        double capMult = J.Num(st?["capMultiple"]) ?? 2, band = J.Num(st?["band"]) ?? 0.20, sectorCap = J.Num(st?["sectorCap"]) ?? 0.25,
               industryCap = J.Num(st?["industryCap"]) ?? 0.15, maxCorr = J.Num(st?["maxAvgCorrelation"]) ?? 0.5,
               sellMax = J.Num(st?["sellRatedMax"]) ?? 0.10, rf = J.Num(st?["riskFreeRate"]) ?? 0.04,
               cashReserve = J.Num(st?["cashReservePct"]) ?? 0.0, minTrade = J.Num(st?["minTradeNotional"]) ?? 25,
               specCap = J.Num(st?["speculationCap"]) ?? 0.05, specNameCap = J.Num(st?["speculationNameCap"]) ?? 0.01,
               specCeiling = J.Num(st?["speculationCeiling"]) ?? 0.10;
        int minSectors = J.Int(st?["minSectors"]) ?? 8;
        bool tilt = J.Bool(st?["tiltByScore"], "tiltByScore") ?? false;
        string benchmark = J.Str(st?["benchmark"]) ?? "SPY";
        string account = (J.Str(doc["accountType"]) ?? "taxable").ToLowerInvariant();
        var asOf = J.Str(doc["asOf"]) is { } ao ? J.UtcDate(ao) : DateTime.UtcNow.Date;
        var inputWarnings = new List<string>();
        double cash = J.Num(doc["cash"]) ?? 0;
        if (J.Num(doc["cash"]) is null) inputWarnings.Add("cash not supplied: assumed 0");

        var holdings = new List<Holding>();
        foreach (var h in doc["holdings"]?.AsArray() ?? [])
        {
            if (h is null) continue;
            var sym = J.Str(h["symbol"])!.ToUpperInvariant();
            var qty = J.Num(h["qty"]) ?? 0;
            var mvIn = J.Num(h["marketValue"] ?? h["market_value"]);
            var pxIn = J.Num(h["currentPrice"] ?? h["current_price"]);
            if (mvIn is null && (pxIn is null || J.Num(h["qty"]) is null))
                throw new RefusalException($"holding {sym}: no marketValue and no qty x currentPrice - cannot size it; refresh positions (Alpaca get_all_positions)");
            var mv = mvIn ?? qty * pxIn!.Value;
            var rating = J.Str(h["rating"])?.Trim().ToUpperInvariant();
            if (rating is not null && rating is not ("BUY" or "HOLD" or "SELL"))
            {
                inputWarnings.Add($"holding {sym}: rating '{rating}' is not BUY/HOLD/SELL - treated as unrated (REDUCE from the community band is not a SELL)");
                rating = null;
            }
            var sleeve = J.Str(h["sleeve"])?.Trim().ToLowerInvariant();
            bool isSpec = sleeve == "speculative";
            if (sleeve is not (null or "" or "core" or "speculative"))
                inputWarnings.Add($"holding {sym}: sleeve '{sleeve}' is not 'speculative' - treated as a core holding");
            var cost = J.Num(h["costBasis"] ?? h["cost_basis"]);
            var score = J.Num(h["score"]);
            if (isSpec && (rating is not null || score is not null))
            {
                inputWarnings.Add($"holding {sym}: rating and score are ignored for a SPECULATIVE sleeve holding (it is outside StockVal's scope)");
                (rating, score) = (null, null);
            }
            if (isSpec && cost is null) inputWarnings.Add($"holding {sym}: costBasis missing - the sleeve's at-cost caps use its market value instead");
            holdings.Add(new Holding(sym, qty, mv, cost, J.Str(h["sector"]) ?? "Unknown", J.Str(h["industry"]) ?? "Unknown", rating, score, isSpec));
        }
        if (holdings.Count == 0) throw new RefusalException("no holdings");
        double invested = holdings.Sum(h => h.Mv), total = invested + cash;
        var w = holdings.ToDictionary(h => h.Symbol, h => h.Mv / invested);

        // --- Concentration
        double hhi = w.Values.Sum(x => x * x), neff = 1 / hhi;
        double target = 1.0 / Math.Max(targetN, 1), cap = capMult * target;
        var sectors = holdings.GroupBy(h => h.Sector).ToDictionary(g => g.Key, g => g.Sum(h => w[h.Symbol]));
        var industries = holdings.GroupBy(h => h.Industry).ToDictionary(g => g.Key, g => g.Sum(h => w[h.Symbol]));
        double sellWeight = holdings.Where(h => h.Rating == "SELL").Sum(h => w[h.Symbol]);
        var scoredH = holdings.Where(h => h.Score.HasValue).ToList();
        double? wScore = scoredH.Count > 0 ? scoredH.Sum(h => w[h.Symbol] * h.Score!.Value) / scoredH.Sum(h => w[h.Symbol]) : null;

        // --- Risk model (weekly returns on dates common to all covered symbols)
        var warnings = new List<string>(inputWarnings);
        var covered = holdings.Where(h => bars.TryGetValue(h.Symbol, out var b) && b.Count >= 27 && (b[^1].t - b[0].t).TotalDays >= 330).Select(h => h.Symbol).ToList();
        foreach (var h in holdings.Where(h => !covered.Contains(h.Symbol))) warnings.Add($"{h.Symbol}: less than ~1 year of bars - excluded from risk model");
        JsonObject risk = new();
        var rcRows = new JsonArray();
        double? avgCorr = null, dr = null;
        if (covered.Count >= 2)
        {
            var dates = covered.Select(s => bars[s].Select(x => x.t).ToHashSet()).Aggregate((x, y) => { x.IntersectWith(y); return x; }).OrderBy(d => d).ToList();
            var gaps = dates.Zip(dates.Skip(1), (a, b) => (b - a).TotalDays).ToList();
            double ppy = gaps.Count > 0 ? Math.Round(365.25 / Stat.Median(gaps)!.Value) : 52;
            if (ppy >= 200) ppy = 252;
            if (dates.Count < 27) warnings.Add($"only {dates.Count} common bar dates across holdings - risk model skipped (are all bar files the same timeframe and period?)");
            else {
            if (dates.Count < 53) warnings.Add($"only {dates.Count} common bar dates across holdings - risk statistics are noisy");
            var idx = covered.Select(s => bars[s].Where(x => dates.Contains(x.t)).OrderBy(x => x.t).Select(x => x.c).ToArray()).ToArray();
            int T = dates.Count - 1, N = covered.Count;
            var R = new double[T, N];
            for (int j = 0; j < N; j++) for (int t = 0; t < T; t++) R[t, j] = idx[j][t + 1] / idx[j][t] - 1;
            var (S, Corr, shrink) = LedoitWolf(R);
            var wc = covered.Select(s => w[s]).ToArray(); var ws = wc.Sum(); for (int j = 0; j < N; j++) wc[j] /= ws;
            var Sw = new double[N];
            for (int i = 0; i < N; i++) for (int j = 0; j < N; j++) Sw[i] += S[i, j] * wc[j];
            double varP = 0; for (int i = 0; i < N; i++) varP += wc[i] * Sw[i];
            double sigP = Math.Sqrt(varP);
            double sumWSig = 0; for (int i = 0; i < N; i++) sumWSig += wc[i] * Math.Sqrt(S[i, i]);
            dr = sumWSig / sigP;
            double cs = 0; int cn = 0; for (int i = 0; i < N; i++) for (int j = i + 1; j < N; j++) { cs += Corr[i, j]; cn++; }
            avgCorr = cs / cn;
            for (int i = 0; i < N; i++)
            {
                var pct = wc[i] * Sw[i] / varP;
                rcRows.Add(new JsonObject { ["symbol"] = covered[i], ["weight"] = Out.R(wc[i]), ["riskContributionPct"] = Out.R(pct), ["ratio"] = Out.R(pct / wc[i], 2), ["annualVol"] = Out.R(Math.Sqrt(S[i, i] * ppy)), ["flag"] = pct > 2 * wc[i] });
            }

            // Historical series of current weights.
            var pr = new double[T]; for (int t = 0; t < T; t++) for (int j = 0; j < N; j++) pr[t] += wc[j] * R[t, j];
            var nav = new List<double> { 1 }; foreach (var r in pr) nav.Add(nav[^1] * (1 + r));
            double annRet = Math.Pow(nav[^1], ppy / T) - 1, annVol = Stat.StDev(pr) * Math.Sqrt(ppy);
            var downside = pr.Where(r => r < 0).ToList();
            double ddev = downside.Count > 1 ? Math.Sqrt(downside.Sum(r => r * r) / pr.Length) * Math.Sqrt(ppy) : double.NaN;
            risk["observations"] = T; risk["barsPerYear"] = ppy; risk["ledoitWolfShrinkage"] = Out.R(shrink);
            risk["annualVolatilityModel"] = Out.R(sigP * Math.Sqrt(ppy)); risk["annualVolatilityHistorical"] = Out.R(annVol);
            risk["annualReturnHistorical"] = Out.R(annRet); risk["maxDrawdown"] = Out.R(Prices.MaxDrawdown(nav));
            risk["sharpe"] = Out.R((annRet - rf) / annVol, 2); risk["sortino"] = Out.R((annRet - rf) / ddev, 2);
            risk["coverageWeight"] = Out.R(ws);
            if (bars.TryGetValue(benchmark, out var bb))
            {
                var bmap = bb.ToDictionary(x => x.t, x => x.c);
                if (dates.All(bmap.ContainsKey))
                {
                    var br = new double[T]; for (int t = 0; t < T; t++) br[t] = bmap[dates[t + 1]] / bmap[dates[t]] - 1;
                    double mb = br.Average(), mp = pr.Average(), cov = 0, vb = 0;
                    for (int t = 0; t < T; t++) { cov += (pr[t] - mp) * (br[t] - mb); vb += (br[t] - mb) * (br[t] - mb); }
                    risk["beta"] = Out.R(cov / vb, 2);
                    risk["trackingError"] = Out.R(Stat.StDev(pr.Zip(br, (p, b) => p - b).ToList()) * Math.Sqrt(ppy));
                    risk["benchmark"] = benchmark;
                }
                else warnings.Add($"benchmark {benchmark} bars do not cover all portfolio dates - beta omitted");
            }
            else warnings.Add($"no bars for benchmark {benchmark} - beta/tracking error omitted");
            }
        }
        else warnings.Add("risk model needs weekly bars for at least 2 holdings");

        // --- Scorecard
        var checks = new JsonArray();
        void Check(string rule, double? value, string threshold, string status, string? detail = null)
            => checks.Add(new JsonObject { ["rule"] = rule, ["value"] = Out.R(value), ["threshold"] = threshold, ["status"] = status, ["detail"] = detail });
        // Sleeve holdings are capped by the sleeve rules below, so the count, cap and floor checks cover core holdings only.
        var core = holdings.Where(h => !h.Spec).ToList();
        var spec = holdings.Where(h => h.Spec).ToList();
        int n = core.Count;
        Check("holdings count", n, $">= {targetN} (extreme diversification); >= 30 minimum", n >= targetN ? "pass" : n >= 30 ? "warn" : "fail");
        Check("effective N (1/HHI)", neff, $">= 0.7 x N and >= 30", neff >= 0.7 * n && neff >= 30 ? "pass" : neff >= 20 ? "warn" : "fail");
        var overCap = core.Where(h => w[h.Symbol] > cap).Select(h => $"{h.Symbol} {w[h.Symbol]:P1}").ToList();
        Check("position cap", core.Count > 0 ? core.Max(h => w[h.Symbol]) : null, $"<= {cap:P1} ({capMult}x target)", overCap.Count == 0 ? "pass" : "fail", overCap.Count > 0 ? string.Join(", ", overCap) : null);
        var tiny = core.Where(h => w[h.Symbol] < 0.5 * target).Select(h => h.Symbol).ToList();
        Check("position floor", core.Count > 0 ? core.Min(h => w[h.Symbol]) : null, $">= {0.5 * target:P2} (0.5x target)", tiny.Count == 0 ? "pass" : "warn", tiny.Count > 0 ? string.Join(", ", tiny) : null);
        var knownSectors = sectors.Keys.Where(k => k != "Unknown").ToList();
        Check("sector count", knownSectors.Count, $">= {minSectors} of 11 GICS sectors", knownSectors.Count >= minSectors ? "pass" : "fail");
        var bigSectors = sectors.Where(kv => kv.Value > sectorCap).Select(kv => $"{kv.Key} {kv.Value:P0}").ToList();
        Check("sector cap", sectors.Values.Max(), $"<= {sectorCap:P0}", bigSectors.Count == 0 ? "pass" : "fail", bigSectors.Count > 0 ? string.Join(", ", bigSectors) : null);
        var bigInd = industries.Where(kv => kv.Value > industryCap && kv.Key != "Unknown").Select(kv => $"{kv.Key} {kv.Value:P0}").ToList();
        Check("industry cap", industries.Where(kv => kv.Key != "Unknown").Select(kv => kv.Value).DefaultIfEmpty(0).Max(), $"<= {industryCap:P0}", bigInd.Count == 0 ? "pass" : "fail", bigInd.Count > 0 ? string.Join(", ", bigInd) : null);
        if (sectors.ContainsKey("Unknown")) warnings.Add("some holdings have no sector: sector/industry checks are incomplete");
        if (avgCorr is { } ac) Check("average pairwise correlation", ac, $"<= {maxCorr}", ac <= maxCorr ? "pass" : "fail");
        if (dr is { } d) Check("diversification ratio", d, ">= 1.4 (higher is better)", d >= 1.4 ? "pass" : d >= 1.2 ? "warn" : "fail");
        int rcFlags = rcRows.Count(r => r!["flag"]!.GetValue<bool>());
        if (rcRows.Count > 0) Check("risk contribution", rcFlags, "no name > 2x its weight share", rcFlags == 0 ? "pass" : "warn");
        Check("weight in SELL-rated names", sellWeight, $"<= {sellMax:P0}", sellWeight <= sellMax ? "pass" : "fail");

        // --- Speculation sleeve: capped at cost on the way in (whole sleeve and per name), and by a ceiling at market value.
        // Percentages are of the whole portfolio (holdings plus cash).
        double specMv = spec.Sum(h => h.Mv), specCost = spec.Sum(h => h.Cost);
        double specCostPct = specCost / total, specMvPct = specMv / total;
        var specBreaches = new List<string>();
        if (specCostPct > specCap) specBreaches.Add($"sleeve cost is {specCostPct:P2} of the portfolio, above the {specCap:P1} cap at cost: no new sleeve buys");
        var overName = spec.Where(h => h.Cost / total > specNameCap).ToList();
        foreach (var h in overName) specBreaches.Add($"{h.Symbol}: cost is {h.Cost / total:P2} of the portfolio, above the {specNameCap:P1} per-name cap at cost: do not add to it");
        if (specMvPct > specCeiling) specBreaches.Add($"sleeve market value is {specMvPct:P2} of the portfolio, above the {specCeiling:P1} ceiling: trims proposed");
        double specCapacity = Math.Max(0, Math.Min(specCap * total - specCost, specCeiling * total - specMv));
        if (spec.Count > 0)
        {
            Check("speculation sleeve at cost", specCostPct, $"<= {specCap:P1} of the portfolio at cost", specCostPct <= specCap ? "pass" : "fail");
            Check("speculation name cap at cost", spec.Max(h => h.Cost / total), $"<= {specNameCap:P1} of the portfolio per name at cost", overName.Count == 0 ? "pass" : "fail", overName.Count > 0 ? string.Join(", ", overName.Select(h => h.Symbol)) : null);
            Check("speculation ceiling at market", specMvPct, $"<= {specCeiling:P1} of the portfolio at market value", specMvPct <= specCeiling ? "pass" : "fail");
        }
        var unrated = core.Where(h => h.Rating is null).Select(h => h.Symbol).ToList();
        if (unrated.Count > 0) warnings.Add($"{unrated.Count} holdings have no company-value-evaluator rating: {string.Join(", ", unrated.Take(15))}{(unrated.Count > 15 ? ", ..." : "")}");

        // --- Rebalancing proposal
        var intents = new List<(Holding h, string side, double amt, string reason)>();
        var keep = core.Where(h => h.Rating != "SELL").ToList();
        double investable = total * (1 - cashReserve);
        var tgt = new Dictionary<string, double>();
        if (keep.Count > 0)
        {
            if (tilt)
            {
                var unscored = keep.Where(h => h.Score is null).Select(h => h.Symbol).ToList();
                if (unscored.Count > 0) warnings.Add($"tiltByScore: {unscored.Count} unscored holdings treated as score 50: {string.Join(", ", unscored.Take(10))}");
                var mult = keep.ToDictionary(h => h.Symbol, h => Stat.Clamp(0.5 + (h.Score ?? 50) / 100 * 1.5, 0.5, 2.0));
                var sm = mult.Values.Sum();
                foreach (var h in keep) tgt[h.Symbol] = mult[h.Symbol] / sm;
            }
            else foreach (var h in keep) tgt[h.Symbol] = 1.0 / keep.Count;
        }
        if (keep.Count > 0 && 1.0 / keep.Count > cap)
            warnings.Add($"with {keep.Count} names equal weight is {1.0 / keep.Count:P1}, above the {cap:P1} cap - add names (run value-candidate-screener) rather than forcing sales to cash");

        var lossSales = (doc["lossSales"] as JsonArray)?.Select(x => (sym: J.Str(x!["symbol"])!.ToUpperInvariant(), date: J.UtcDate(J.Str(x["date"])!))).ToList() ?? [];
        var recentBuys = (doc["recentBuys"] as JsonArray)?.Select(x => (sym: J.Str(x!["symbol"])!.ToUpperInvariant(), date: J.UtcDate(J.Str(x["date"])!))).ToList() ?? [];
        double cashAvail = cash - total * cashReserve;
        var hBy = holdings.ToDictionary(h => h.Symbol);

        // Wash-sale window (IRS): a loss sale is disallowed if the same security is bought within 30 days before or after it.
        // Selling at a loss today: purchases in the 30 days up to asOf are a risk (later purchases are covered by the
        // "do not repurchase for 31 days" note). Buying today: loss sales in the 30 days up to asOf are a risk.
        // Entries dated after asOf have not happened yet and are ignored.
        bool InLast30Days(DateTime d) => (asOf - d).TotalDays is >= 0 and <= 30;

        JsonObject Trade(Holding h, string side, double notional, string reason)
        {
            var price = h.Qty != 0 ? h.Mv / h.Qty : (double?)null;
            var t = new JsonObject
            {
                ["symbol"] = h.Symbol, ["side"] = side, ["notional"] = Math.Round(notional, 2),
                ["approxQty"] = side == "sell" && notional >= h.Mv - 0.01 ? h.Qty : price is > 0 ? Math.Floor(notional / price.Value * 1000) / 1000 : null,
                ["fullExit"] = side == "sell" && notional >= h.Mv - 0.01, ["reason"] = reason,
            };
            if (h.Spec) t["sleeve"] = "speculative";
            var notes = new List<string>();
            if (side == "sell" && h.CostBasis is { } cb && h.Mv > 0)
            {
                var gainOnSale = (h.Mv - cb) * notional / h.Mv;
                t["estRealizedGain"] = Math.Round(gainOnSale, 2);
                if (account == "taxable" && gainOnSale > 0) notes.Add("realizes a gain: in a taxable account prefer high-basis / long-term lots, or widen the band for this name");
                if (gainOnSale < 0 && recentBuys.Any(b => b.sym == h.Symbol && InLast30Days(b.date)))
                    notes.Add("WASH SALE RISK: loss sale within 30 days of a purchase of the same security - loss may be disallowed");
                if (gainOnSale < 0) notes.Add("loss sale: do not repurchase (any account, incl. IRA) for 31 days");
            }
            if (side == "buy" && lossSales.FirstOrDefault(s => s.sym == h.Symbol && InLast30Days(s.date)) is { sym: not null } ls)
                { notes.Add($"WASH SALE RISK: sold at a loss on {ls.date:yyyy-MM-dd}; defer buy until {ls.date.AddDays(31):yyyy-MM-dd}"); t["deferUntil"] = ls.date.AddDays(31).ToString("yyyy-MM-dd"); }
            t["taxNotes"] = new JsonArray(notes.Select(x => (JsonNode?)x).ToArray());
            return t;
        }

        foreach (var h in holdings.Where(h => h.Rating == "SELL"))
        { intents.Add((h, "sell", h.Mv, "rated SELL by company-value-evaluator")); cashAvail += h.Mv; }

        // Sleeve above its ceiling at market value: trim to the ceiling, largest overweight first (overweight = market value
        // above an equal share of the ceiling). Sleeve names are never bought here - a fall in price is not a reason to add.
        double specTrimmed = 0;
        if (specMv > specCeiling * total)
        {
            double share = specCeiling * total / spec.Count, left = specMv - specCeiling * total;
            foreach (var h in spec.OrderByDescending(h => h.Mv - share))
            {
                var amt = Math.Min(left, Math.Max(0, h.Mv - share));
                if (amt < minTrade)
                {
                    if (amt > 0) warnings.Add($"sleeve trim of {h.Symbol} ({amt:F2}) is below minTradeNotional - not proposed");
                    continue;
                }
                intents.Add((h, "sell", amt, $"SPECULATIVE sleeve is {specMvPct:P2} of the portfolio at market value, above the {specCeiling:P1} ceiling; trim to the ceiling, largest overweight first"));
                cashAvail += amt; left -= amt; specTrimmed += amt;
            }
        }
        // Core names are sized against what is investable outside the sleeve.
        double coreInvestable = investable - (specMv - specTrimmed);

        var buys = new List<(Holding h, double amt, string reason)>();
        foreach (var h in keep)
        {
            var cw = h.Mv / coreInvestable; var tw = tgt[h.Symbol];
            double lo = tw * (1 - band), hi = Math.Min(tw * (1 + band), Math.Max(cap, tw));
            if (cw > hi)
            {
                var amt = (cw - hi) * coreInvestable;
                if (amt >= minTrade) { intents.Add((h, "sell", amt, $"weight {cw:P2} above band edge {hi:P2} (target {tw:P2}); trim to edge")); cashAvail += amt; }
            }
            else if (cw < lo) buys.Add((h, (lo - cw) * coreInvestable, $"weight {cw:P2} below band edge {lo:P2} (target {tw:P2}); add to edge"));
        }
        // Fund band breaches first (most underweight first), then route leftover cash to remaining underweights toward target.
        foreach (var b in buys.OrderByDescending(b => b.amt / coreInvestable / tgt[b.h.Symbol]))
        {
            var amt = Math.Min(b.amt, Math.Max(0, cashAvail));
            if (amt < minTrade) { warnings.Add($"insufficient cash to restore {b.h.Symbol} to its band"); continue; }
            intents.Add((b.h, "buy", amt, b.reason + (amt < b.amt - 0.01 ? " (partially funded)" : ""))); cashAvail -= amt;
        }
        if (cashAvail >= minTrade)
        {
            var post = holdings.ToDictionary(h => h.Symbol, h => h.Mv);
            foreach (var t in intents) post[t.h.Symbol] += (t.side == "buy" ? 1 : -1) * t.amt;
            var gaps = keep.Select(h => (h, gap: tgt[h.Symbol] * coreInvestable - post[h.Symbol])).Where(x => x.gap > minTrade).ToList();
            var totalGap = gaps.Sum(x => x.gap);
            foreach (var (h, gap) in gaps)
            {
                var amt = Math.Min(gap, cashAvail * gap / totalGap);
                if (amt >= minTrade) intents.Add((h, "buy", amt, "cash routed to underweight (toward target)"));
            }
        }

        // One ticket per symbol and side.
        var trades = intents.GroupBy(t => (t.h.Symbol, t.side))
            .Select(g => Trade(g.First().h, g.Key.side, g.Sum(x => x.amt), string.Join("; ", g.Select(x => x.reason))))
            .OrderBy(t => t["side"]!.ToString() == "sell" ? 0 : 1).ThenByDescending(t => J.Num(t["notional"])).ToList();

        // Net per symbol for the after-state.
        var after = holdings.ToDictionary(h => h.Symbol, h => h.Mv);
        foreach (var t in trades) after[t["symbol"]!.ToString()] += (t["side"]!.ToString() == "buy" ? 1 : -1) * J.Num(t["notional"])!.Value;
        var afterInv = after.Values.Where(v => v > 0.01).Sum();
        var aw = after.Where(kv => kv.Value > 0.01).ToDictionary(kv => kv.Key, kv => kv.Value / afterInv);
        double? aHhi = aw.Count > 0 ? aw.Values.Sum(x => x * x) : null;
        var aSect = aw.GroupBy(kv => hBy[kv.Key].Sector).ToDictionary(g => g.Key, g => g.Sum(x => x.Value));

        return new JsonObject
        {
            ["asOf"] = asOf.ToString("yyyy-MM-dd"), ["accountType"] = account,
            ["totals"] = new JsonObject { ["invested"] = Math.Round(invested, 2), ["cash"] = Math.Round(cash, 2), ["cashPct"] = Out.R(cash / total) },
            ["settings"] = new JsonObject { ["targetN"] = targetN, ["targetWeight"] = Out.R(target), ["cap"] = Out.R(cap), ["band"] = band, ["sectorCap"] = sectorCap, ["industryCap"] = industryCap, ["minSectors"] = minSectors, ["tiltByScore"] = tilt },
            ["concentration"] = new JsonObject
            {
                ["holdings"] = holdings.Count, ["hhi"] = Out.R(hhi), ["effectiveN"] = Out.R(neff, 1),
                ["topWeights"] = new JsonArray(w.OrderByDescending(kv => kv.Value).Take(10).Select(kv => (JsonNode?)new JsonObject { ["symbol"] = kv.Key, ["weight"] = Out.R(kv.Value) }).ToArray()),
                ["sectors"] = new JsonObject(sectors.OrderByDescending(kv => kv.Value).Select(kv => KeyValuePair.Create(kv.Key, (JsonNode?)Out.R(kv.Value)))),
                ["industries"] = new JsonObject(industries.OrderByDescending(kv => kv.Value).Take(15).Select(kv => KeyValuePair.Create(kv.Key, (JsonNode?)Out.R(kv.Value)))),
            },
            ["risk"] = risk,
            ["correlation"] = new JsonObject { ["averagePairwise"] = Out.R(avgCorr), ["diversificationRatio"] = Out.R(dr, 2) },
            ["riskContributions"] = new JsonArray(rcRows.OrderByDescending(r => J.Num(r!["riskContributionPct"])).Select(r => r!.DeepClone()).ToArray()),
            ["valueOverlay"] = new JsonObject { ["weightedScore"] = Out.R(wScore, 1), ["weightInSellRated"] = Out.R(sellWeight), ["unrated"] = unrated.Count },
            ["speculation"] = new JsonObject
            {
                ["label"] = "SPECULATIVE", ["holdings"] = spec.Count, ["cost"] = Math.Round(specCost, 2), ["marketValue"] = Math.Round(specMv, 2),
                ["costPct"] = Out.R(specCostPct), ["marketPct"] = Out.R(specMvPct),
                ["caps"] = new JsonObject { ["speculationCap"] = specCap, ["speculationNameCap"] = specNameCap, ["speculationCeiling"] = specCeiling },
                ["capacityAtCost"] = Math.Round(specCapacity, 2), ["maxNewNameAtCost"] = Math.Round(Math.Min(specCapacity, specNameCap * total), 2),
                ["names"] = new JsonArray(spec.Select(h => (JsonNode?)new JsonObject
                {
                    ["symbol"] = h.Symbol, ["label"] = "SPECULATIVE", ["cost"] = Math.Round(h.Cost, 2), ["costBasisKnown"] = h.CostBasis is not null,
                    ["marketValue"] = Math.Round(h.Mv, 2), ["costPct"] = Out.R(h.Cost / total), ["marketPct"] = Out.R(h.Mv / total),
                }).ToArray()),
                ["breaches"] = new JsonArray(specBreaches.Select(x => (JsonNode?)x).ToArray()),
                ["rules"] = "Sleeve names are sized by the caps, not by targetN, tilts or ratings. New buys must fit capacityAtCost and maxNewNameAtCost. They are never bought on a band breach or a price fall, and are trimmed only above the ceiling.",
            },
            ["scorecard"] = checks,
            ["proposedTrades"] = new JsonArray(trades.Select(t => (JsonNode?)t).ToArray()),
            ["after"] = new JsonObject
            {
                ["holdings"] = aw.Count, ["hhi"] = Out.R(aHhi), ["effectiveN"] = Out.R(1 / aHhi, 1), ["maxWeight"] = Out.R(aw.Count > 0 ? aw.Values.Max() : null),
                ["maxSector"] = Out.R(aSect.Count > 0 ? aSect.Values.Max() : null), ["cashAfter"] = Math.Round(total - afterInv, 2),
            },
            ["warnings"] = new JsonArray(warnings.Select(x => (JsonNode?)x).ToArray()),
            ["status"] = "PROPOSAL - NOT EXECUTED",
            ["disclaimer"] = "Educational output, not financial or tax advice. Trades are proposals for a paper account; nothing was executed.",
        };
    }

    // Ledoit & Wolf (2004) shrinkage of the sample covariance toward a scaled identity. Returns (shrunk cov, sample corr, intensity).
    static (double[,] cov, double[,] corr, double shrink) LedoitWolf(double[,] X)
    {
        int T = X.GetLength(0), N = X.GetLength(1);
        var mean = new double[N];
        for (int j = 0; j < N; j++) { for (int t = 0; t < T; t++) mean[j] += X[t, j]; mean[j] /= T; }
        var Z = new double[T, N];
        for (int t = 0; t < T; t++) for (int j = 0; j < N; j++) Z[t, j] = X[t, j] - mean[j];
        var S = new double[N, N];
        for (int i = 0; i < N; i++) for (int j = i; j < N; j++)
        {
            double s = 0; for (int t = 0; t < T; t++) s += Z[t, i] * Z[t, j];
            S[i, j] = S[j, i] = s / T;
        }
        double mu = 0; for (int i = 0; i < N; i++) mu += S[i, i]; mu /= N;
        double d2 = 0; for (int i = 0; i < N; i++) for (int j = 0; j < N; j++) { var x = S[i, j] - (i == j ? mu : 0); d2 += x * x; }
        double b2 = 0;
        for (int t = 0; t < T; t++)
        {
            double acc = 0;
            for (int i = 0; i < N; i++) for (int j = 0; j < N; j++) { var x = Z[t, i] * Z[t, j] - S[i, j]; acc += x * x; }
            b2 += acc;
        }
        b2 /= (double)T * T;
        b2 = Math.Min(b2, d2);
        double shrink = d2 > 0 ? b2 / d2 : 1;
        var C = new double[N, N]; var R = new double[N, N];
        for (int i = 0; i < N; i++) for (int j = 0; j < N; j++)
        {
            C[i, j] = shrink * (i == j ? mu : 0) + (1 - shrink) * S[i, j];
            R[i, j] = S[i, j] / Math.Sqrt(S[i, i] * S[j, j]);
        }
        return (C, R, shrink);
    }
}

// ---------------------------------------------------------------------------------------------
// bars: optional direct Alpaca Market Data fetch, so large bar sets need not pass through the model's context.
// Same data as the Alpaca MCP get_stock_bars tool; read-only market data, never trading endpoints.
// ---------------------------------------------------------------------------------------------

static class AlpacaBars
{
    public static async Task Run(Args a)
    {
        if (a.Positional.Count == 0) throw new UsageException("bars: symbols required");
        var key = Environment.GetEnvironmentVariable("APCA_API_KEY_ID");
        var secret = Environment.GetEnvironmentVariable("APCA_API_SECRET_KEY");
        if (string.IsNullOrEmpty(key) || string.IsNullOrEmpty(secret))
            throw new RefusalException("APCA_API_KEY_ID / APCA_API_SECRET_KEY not set: use the Alpaca MCP get_stock_bars tool and save its output instead");
        var outPath = a.Str("out") ?? throw new UsageException("--out required");
        var syms = a.Positional.SelectMany(p => p.Split(',', StringSplitOptions.RemoveEmptyEntries | StringSplitOptions.TrimEntries)).Select(s => s.ToUpperInvariant()).Distinct().ToList();
        var start = DateTime.UtcNow.AddDays(-365.25 * (a.Num("years") ?? 3)).ToString("yyyy-MM-dd");
        var tf = a.Str("timeframe") ?? "1Week"; var feed = a.Str("feed") ?? "iex";
        var baseUrl = Environment.GetEnvironmentVariable("APCA_DATA_URL") ?? "https://data.alpaca.markets";

        using var http = new HttpClient();
        http.DefaultRequestHeaders.Add("APCA-API-KEY-ID", key);
        http.DefaultRequestHeaders.Add("APCA-API-SECRET-KEY", secret);
        var all = new JsonObject();
        int requests = 0;
        foreach (var chunk in syms.Chunk(50))
        {
            string? token = null;
            int retries = 0;
            do
            {
                var url = $"{baseUrl}/v2/stocks/bars?symbols={Uri.EscapeDataString(string.Join(',', chunk))}&timeframe={tf}&start={start}&adjustment=all&feed={feed}&limit=10000"
                        + (string.IsNullOrEmpty(token) ? "" : $"&page_token={Uri.EscapeDataString(token)}");
                using var resp = await http.GetAsync(url);
                requests++;
                int status = (int)resp.StatusCode;
                if (status == 429 || status >= 500)
                {
                    if (++retries > 5) throw new HttpRequestException($"Alpaca returned {status} after 5 retries: {await resp.Content.ReadAsStringAsync()}");
                    await Kit.RetryDelay(3.0 * retries);
                    token ??= ""; // keep the loop alive for a first-page retry
                    continue;
                }
                retries = 0;
                // bad keys, bad symbol, plan limits: an error, not a refusal for missing data
                if (!resp.IsSuccessStatusCode) throw new HttpRequestException($"Alpaca returned {status}: {await resp.Content.ReadAsStringAsync()}");
                var doc = JsonNode.Parse(await resp.Content.ReadAsStringAsync())!;
                foreach (var kv in doc["bars"]?.AsObject() ?? new JsonObject())
                {
                    if (all[kv.Key] is not JsonArray list) all[kv.Key] = list = new JsonArray();
                    foreach (var b in kv.Value!.AsArray()) list.Add(new JsonObject { ["t"] = b!["t"]!.ToString(), ["c"] = J.Num(b["c"]) });
                }
                token = doc["next_page_token"]?.GetValue<string?>();
                await Task.Delay(350); // stay under the free plan's 200 calls/minute
            } while (token is not null);
        }
        File.WriteAllText(outPath, new JsonObject { ["bars"] = all }.ToJsonString());
        var missingSyms = syms.Where(s => all[s] is null).ToList();
        Out.Write(new { status = missingSyms.Count == 0 ? "ok" : "partial", file = outPath, requests, symbols = all.Count, missing = missingSyms,
            barsPerSymbol = all.ToDictionary(kv => kv.Key, kv => kv.Value!.AsArray().Count) });
    }
}
