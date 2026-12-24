#!/usr/bin/env python3
# valuekit - deterministic calculators for the value-investing skills.
#
# Every command prints JSON on stdout. Exit codes: 0 = ok, 1 = usage error (message on stderr only), 2 = refused
# (insufficient/stale data, or no Alpaca keys for `bars`), 3 = error, or `fetch` got nothing (`fetch` exits 0 when at
# least one ticker was fetched; check its per-ticker rows).
# Nothing here places orders. Alpaca data is normally passed in as files the agent saved; the optional `bars` command
# reads Alpaca market data (read-only) directly.
#
#   python3 valuekit.py edgar AAPL[,MSFT,...] [--tickers-file f] [--years 10] [--user-agent "Name email@x"] [--out-dir dir]
#                              [--replace-manual]
#   python3 valuekit.py fetch AAPL[,MSFT,...] [--tickers-file f] [--out-dir dir] [--source auto|data|edgar] [--max-age-days 10]
#                              [--years 10] [--user-agent "Name email@x"] [--replace-manual]
#   python3 valuekit.py config [--sec-user-agent "Name email@x"] [--local] [--clear]
#   python3 valuekit.py version
#   python3 valuekit.py stockval --equity 10 --apc 0.20 --rr 0.10 --payout 0.5 [--price 25]
#   python3 valuekit.py facts AAPL|fundamentals.json [--user-agent "Name email@x"] [--out facts.json]   (description only, no valuation)
#   python3 valuekit.py implied --price 50 --shares 1e9 [--net-cash 0] [--rr 0.10] [--terminal-multiple 15 | --terminal-growth 0.03]
#                              [--years 10] [--fcf F] [--revenue R [--margin-target 0.25] [--revenue-growth 0.30]]   (reverse DCF: what the
#                              price requires you to believe; never a fair value)
#   python3 valuekit.py evaluate fundamentals.json --price 123.45 [--rr 0.10] [--context ctx.json] [--asof 2026-12-18]
#                              [--amendments file|dir | --no-amendments]
#   python3 valuekit.py screen f1.json|dir ... --prices prices.json [--rr 0.10] [--band 0.15] [--rr-overrides f.json]
#                              [--asof 2026-12-18] [--amendments file|dir | --no-amendments]
#   python3 valuekit.py portfolio portfolio.json --bars bars.json [--bars more-bars.json]
#   python3 valuekit.py retro predictions/ --bars bars.json [--fundamentals dir] [--asof 2027-12-18] [--rr 0.10]
#                              (checks recorded predictions: price/return/fundamentals claims get SUPPORTED, REJECTED, PENDING
#                              or INCONCLUSIVE; text claims JUDGE)
#   python3 valuekit.py bars AAPL,MSFT,SPY --out bars.json [--years 3] [--timeframe 1Week] [--feed iex]   (optional: direct
#                              Alpaca REST when APCA_API_KEY_ID/APCA_API_SECRET_KEY are set; otherwise save MCP get_stock_bars output)
#
# Fundamentals: `fetch`/`edgar` write <T>.fundamentals.json, which is never hand-edited. Hand-entered or researched values go
# in <T>.amendments.json beside it ({"ticker", "amendments": [{fy, field, value, source, date, note?, by?}]}); `evaluate` and
# `screen` apply it at run time and list every amended value. `fetch` never touches *.amendments.json and keeps a
# fundamentals file whose top-level "source" is "manual" (status kept-manual) unless --replace-manual is given.
#
# Environment: SEC_USER_AGENT (SEC contact), VALUEKIT_CONFIG (global config file), VALUEKIT_CACHE_DIR (EDGAR cache),
# VALUEKIT_DATA_URL (base URL of a data-branch mirror; unset by default, so `fetch` uses SEC EDGAR), VALUEKIT_SEC_URL (replaces both SEC hosts), APCA_API_KEY_ID,
# APCA_API_SECRET_KEY, APCA_DATA_URL (Alpaca market-data base URL), VALUEKIT_RETRY_SCALE (multiplies SEC/Alpaca retry
# back-off; default 1, tests use 0).
#
# Python 3.9+ standard library only, so it runs in agent sandboxes that have no .NET SDK and no network for packages.
#
# Formulas and their provenance are documented in ../references/*.md. Educational use only - not financial advice.
"""valuekit, Python edition.

A line-by-line port of valuekit.cs (the reference implementation). The two are kept in lockstep by the conformance
suite in tests/valuekit: the C# build produces the golden files and this port must reproduce them (same keys in the
same order, same strings, same numbers). When changing behaviour, change valuekit.cs first, regenerate the goldens,
then mirror the change here.

The first section re-creates the few .NET behaviours the output depends on (banker's rounding in Math.Round,
"P"/"F" number formats, double.ToString, DateTime.Parse, System.Text.Json writing and IEEE division semantics);
everything after it follows the C# file section by section.
"""
import datetime as _dt
import decimal
import fnmatch
import hashlib
import http.client
import json
import math
import os
import platform
import re
import socket
import sys
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from collections import namedtuple

VERSION = "0.2.0"
NL = os.linesep  # Environment.NewLine: used by indented JSON, Console.WriteLine and the files written

# =============================================================================================
# .NET compatibility layer
# =============================================================================================


class UsageError(Exception):
    """Exit 1: message and usage text on stderr."""


class Refusal(Exception):
    """Exit 2: {"status":"refused"} on stdout (insufficient or stale data). With scope, the refusal also carries
    "scope" and the individual "reasons" (e.g. scope "out-of-method": the company is outside StockVal's scope)."""

    def __init__(self, message, scope=None, reasons=None):
        super().__init__(message)
        self.scope = scope
        self.reasons = reasons


class DotNetError(Exception):
    """An exception the C# version raises with a specific .NET type name; reported as "<Type>: <message>"."""

    def __init__(self, type_name, message):
        super().__init__(message)
        self.type_name = type_name


def null_ref():
    return DotNetError("NullReferenceException", "Object reference not set to an instance of an object.")


def reason_of(ex):
    """`$"{ex.GetType().Name}: {ex.Message}"` for the top-level error handler."""
    if isinstance(ex, DotNetError):
        return "%s: %s" % (ex.type_name, ex)
    return "%s: %s" % (type(ex).__name__, ex)


def message_of(ex):
    """`ex.Message` where valuekit.cs catches an exception and reports only its message. Our own exception types carry
    the .NET message; any other exception is a Python-only failure, so its type name is kept to make it diagnosable."""
    if isinstance(ex, (DotNetError, UsageError, Refusal)):
        return str(ex)
    return reason_of(ex)


def describe(ex):
    """A usage problem's own message, otherwise "<Type>: <message>" (Describe in valuekit.cs)."""
    return str(ex) if isinstance(ex, UsageError) else reason_of(ex)


# --- IEEE arithmetic: C# double maths never raises, it yields Infinity or NaN.

INF = float("inf")
NAN = float("nan")


def finite(x):
    return x is not None and not math.isinf(x) and not math.isnan(x)


def div(a, b):
    try:
        return a / b
    except ZeroDivisionError:
        if a != a or a == 0:
            return NAN
        return math.copysign(INF, a) * math.copysign(1.0, b)


def sqrt_(x):
    return NAN if x != x or x < 0 else math.sqrt(x)


def pow_(a, b):
    """Math.Pow: overflow gives Infinity, an undefined result NaN."""
    if a == 0 and b < 0:
        return INF
    try:
        return math.pow(a, b)
    except OverflowError:
        return INF
    except ValueError:
        return NAN


def cmax(a, b):
    """Math.Max: NaN wins."""
    if a != a or b != b:
        return NAN
    return a if a >= b else b


def cmin(a, b):
    """Math.Min: NaN wins."""
    if a != a or b != b:
        return NAN
    return a if a <= b else b


def sign(x):
    """Math.Sign, which throws on NaN."""
    if x != x:
        raise DotNetError("ArithmeticException", "Function does not accept floating point Not-a-Number values.")
    return (x > 0) - (x < 0)


def floor_(x):
    return math.floor(x) if finite(x) else x


def total(xs):
    """Enumerable.Sum for doubles: plain left-to-right addition (Python 3.12+ sum() compensates, C# does not)."""
    s = 0.0
    for x in xs:
        s += x
    return s


def mean_of(xs):
    return total(xs) / len(xs)


def cs_round(v, digits=0):
    """Math.Round(double, int): scale, round half to even, unscale; values >= 1e16 are returned unchanged."""
    if not finite(v) or abs(v) >= 1e16:
        return v
    p = 10.0 ** digits
    r = float(round(v * p)) / p
    return r if r != 0 else math.copysign(0.0, v)


# --- number formatting (invariant culture with PercentPositivePattern/NegativePattern = 1: "15%" not "15 %")


def _special(x):
    if x != x:
        return "NaN"
    if math.isinf(x):
        return "Infinity" if x > 0 else "-Infinity"
    return None


def f_fixed(x, n):
    """x.ToString("Fn"). .NET rounds the exact binary value half to even, as Python's format() does; None -> ""."""
    if x is None:
        return ""
    return _special(x) or format(x, ".%df" % n)


def f_pct(x, n):
    """x.ToString("Pn"): exact value x 100, group separators, "%" suffix; None -> ""."""
    if x is None:
        return ""
    s = _special(x)
    if s:
        return s
    return format(decimal.Decimal(x).scaleb(2), ",.%df" % n) + "%"


def f_num(x):
    """double.ToString() / JSON number: shortest round-trip digits, scientific outside 1e-5 <= |x| < 1e17."""
    s = _special(x)
    if s:
        return s
    if x == 0:
        return "-0" if math.copysign(1.0, x) < 0 else "0"
    r = repr(float(x))
    neg = r.startswith("-")
    mant, _, exp = r.lstrip("-").partition("e")
    ip, _, fp = mant.partition(".")
    digits = ip + fp
    lead = len(digits) - len(digits.lstrip("0"))
    sci = len(ip) + (int(exp) if exp else 0) - lead - 1
    digits = digits[lead:].rstrip("0")
    if -5 < sci < 17:
        if sci >= 0:
            out = digits[: sci + 1].ljust(sci + 1, "0")
            frac = digits[sci + 1:]
        else:
            out, frac = "0", "0" * (-sci - 1) + digits
        out += "." + frac if frac else ""
    else:
        out = digits[0] + ("." + digits[1:] if len(digits) > 1 else "") + "E" + ("+" if sci >= 0 else "-") + "%02d" % abs(sci)
    return "-" + out if neg else out


def opt(fmt, x, *a):
    """`x?.ToString(fmt) ?? "n/a"`."""
    return "n/a" if x is None else fmt(x, *a)


# --- number parsing

_WS = " \t\n\v\f\r"
_DOUBLE = re.compile(r"[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?\Z")
_SPECIAL = re.compile(r"([+-]?)(nan|infinity)\Z", re.I)
_INT = re.compile(r"[+-]?\d+\Z")


def try_parse_double(s):
    """double.TryParse(s, NumberStyles.Float, InvariantCulture): None when not a number."""
    s = s.strip(_WS)
    if _DOUBLE.match(s):
        return float(s)
    m = _SPECIAL.match(s)
    if m:
        if m.group(2).lower() == "nan":
            return NAN
        return -INF if m.group(1) == "-" else INF
    return None


def try_parse_int(s):
    """int.TryParse(s): optional whitespace and sign, Int32 range."""
    s = s.strip(_WS)
    if not _INT.match(s):
        return None
    v = int(s)
    return v if -2 ** 31 <= v < 2 ** 31 else None


def parse_int(s):
    """int.Parse(s, InvariantCulture)."""
    if not _INT.match(s.strip(_WS)):
        raise DotNetError("FormatException", "The input string '%s' was not in a correct format." % s)
    v = try_parse_int(s)
    if v is None:
        raise DotNetError("OverflowException", "Value was either too large or too small for an Int32.")
    return v


# --- strings


def upper_inv(s):
    """ToUpperInvariant: simple (one-to-one) case mapping, so "ß" stays "ß"."""
    return "".join(u if len(u) == 1 else c for c, u in ((c, c.upper()) for c in s))


def lower_inv(s):
    return "".join(u if len(u) == 1 else c for c, u in ((c, c.lower()) for c in s))


class CIDict:
    """Dictionary with StringComparer.OrdinalIgnoreCase: case-insensitive keys, the first spelling of a key is kept,
    enumeration in insertion order."""

    def __init__(self):
        self._d = {}

    def __contains__(self, k):
        return upper_inv(k) in self._d

    def __getitem__(self, k):
        return self._d[upper_inv(k)][1]

    def __setitem__(self, k, v):
        u = upper_inv(k)
        if u in self._d:
            self._d[u][1] = v
        else:
            self._d[u] = [k, v]

    def __len__(self):
        return len(self._d)

    def get(self, k, default=None):
        e = self._d.get(upper_inv(k))
        return default if e is None else e[1]

    def keys(self):
        return [e[0] for e in self._d.values()]

    def items(self):
        return [(e[0], e[1]) for e in self._d.values()]


def unique_dict(pairs):
    """Enumerable.ToDictionary: duplicate keys throw."""
    d = {}
    for k, v in pairs:
        if k in d:
            raise DotNetError("ArgumentException", "An item with the same key has already been added. Key: %s" % k)
        d[k] = v
    return d


def take_last(xs, n):
    return list(xs[-n:]) if n > 0 else []


# --- dates (DateTime is a naive datetime; DateTime.MinValue = datetime.min)

MIN_DATE = _dt.datetime.min
_MONTHS = {m: i + 1 for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"])}
_TIME = r"(?:[T ](\d{1,2}):(\d{2})(?::(\d{2})(?:\.(\d+))?)?)?\s*(Z|[+-]\d{2}(?::?\d{2})?)?"
_ISO = re.compile(r"(\d{4})[-/](\d{1,2})(?:[-/](\d{1,2}))?" + _TIME + r"\Z", re.I)
_US = re.compile(r"(\d{1,2})/(\d{1,2})/(\d{4})" + _TIME + r"\Z", re.I)
_MDY = re.compile(r"([a-z]{3})[a-z]*\.?\s+(\d{1,2}),?\s+(\d{4})\Z", re.I)
_DMY = re.compile(r"(\d{1,2})\s+([a-z]{3})[a-z]*\.?,?\s+(\d{4})\Z", re.I)
_MY = re.compile(r"([a-z]{3})[a-z]*\.?,?\s+(\d{4})\Z", re.I)


def _utcnow():
    return _dt.datetime.now(_dt.timezone.utc).replace(tzinfo=None)


def try_parse_date(s, utc):
    """DateTime.TryParse for the forms the inputs use: ISO 8601 (date, date-time, fraction, Z or offset), yyyy/M/d,
    M/d/yyyy, "Dec 31, 2023", "31 Dec 2023", "Jan 2023", "2023-12". A string with an offset is converted to UTC when
    `utc` (DateTimeStyles.AdjustToUniversal) and to local time otherwise, as .NET does. None when unparseable."""
    s = s.strip()
    m = _ISO.match(s) or _US.match(s)
    try:
        if m:
            g = m.groups()
            if m.re is _US:
                y, mo, d = int(g[2]), int(g[0]), int(g[1])
            else:
                y, mo, d = int(g[0]), int(g[1]), int(g[2] or 1)
            frac = int((g[6] or "0")[:6].ljust(6, "0"))
            v = _dt.datetime(y, mo, d, int(g[3] or 0), int(g[4] or 0), int(g[5] or 0), frac)
            zone = g[7]
            if zone:
                if zone.upper() == "Z":
                    off = 0
                else:
                    hh, mm = zone[1:3], zone[3:].lstrip(":") or "0"
                    off = (int(hh) * 60 + int(mm)) * (-1 if zone[0] == "-" else 1)
                v = v - _dt.timedelta(minutes=off)  # now UTC
                if not utc:
                    v = v.replace(tzinfo=_dt.timezone.utc).astimezone().replace(tzinfo=None)
            return v
        for rx, (mi, di, yi) in ((_MDY, (0, 1, 2)), (_DMY, (1, 0, 2)), (_MY, (0, None, 1))):
            m = rx.match(s)
            if m and m.group(mi + 1).lower() in _MONTHS:
                g = m.groups()
                return _dt.datetime(int(g[yi]), _MONTHS[g[mi].lower()], int(g[di]) if di is not None else 1)
    except ValueError:
        return None
    return None


def parse_date(s, utc=False):
    """DateTime.Parse: FormatException when unparseable."""
    d = try_parse_date(s, utc)
    if d is None:
        raise DotNetError("FormatException", "The string '%s' was not recognized as a valid DateTime." % s)
    return d


def utc_date(s):
    """Dates supplied by the caller are UTC: a "Z"/offset is converted to UTC and a bare date stays as written, so
    results never depend on the machine's time zone."""
    return parse_date(s, utc=True)


def total_days(delta):
    """TimeSpan.TotalDays: ticks / TicksPerDay."""
    ticks = (delta.days * 86400 + delta.seconds) * 10 ** 7 + delta.microseconds * 10
    return float(ticks) / 864000000000.0


def ymd(d):
    return "%04d-%02d-%02d" % (d.year, d.month, d.day)


# --- files


def _io_error(ex, path):
    full = os.path.abspath(path)
    if isinstance(ex, FileNotFoundError):
        if os.path.isdir(os.path.dirname(full)):
            return DotNetError("FileNotFoundException", "Could not find file '%s'." % full)
        return DotNetError("DirectoryNotFoundException", "Could not find a part of the path '%s'." % full)
    if isinstance(ex, (IsADirectoryError, PermissionError)):
        return DotNetError("UnauthorizedAccessException", "Access to the path '%s' is denied." % full)
    return DotNetError("IOException", ex.strerror or str(ex))


def read_all_text(path):
    try:
        with open(path, encoding="utf-8-sig", errors="replace") as f:
            return f.read()
    except OSError as ex:
        raise _io_error(ex, path) from None


def read_all_lines(path):
    return re.split(r"\r\n|\r|\n", read_all_text(path))


def write_all_text(path, text):
    try:
        with open(path, "w", encoding="utf-8", newline="") as f:
            f.write(text)
    except OSError as ex:
        raise _io_error(ex, path) from None


def create_directory(path):
    if path == "":
        raise DotNetError("ArgumentException", "The value cannot be an empty string. (Parameter 'path')")
    os.makedirs(path, exist_ok=True)


# --- JSON (System.Text.Json.Nodes semantics)
# A parsed document is dict/list/str/int/float/bool/None. Floats keep their source text (RawFloat) because .NET
# re-serializes a parsed number exactly as written ("1.50" stays "1.50").


class RawFloat(float):
    __slots__ = ("raw",)

    def __new__(cls, text):
        v = super().__new__(cls, text)
        v.raw = text
        return v


def _reject_constant(name):
    raise ValueError("'%s' is an invalid JSON literal" % name)


def _object(pairs):
    d = {}
    for k, v in pairs:
        if k in d:
            raise DotNetError("ArgumentException", "An item with the same key has already been added. Key: %s (Parameter 'key')" % k)
        d[k] = v
    return d


def parse_json(text):
    """JsonNode.Parse. Parse errors are reported as .NET's JsonReaderException (message wording differs)."""
    try:
        return json.loads(text, parse_float=RawFloat, parse_constant=_reject_constant, object_pairs_hook=_object)
    except json.JSONDecodeError as ex:
        raise DotNetError("JsonReaderException", "%s. LineNumber: %d | BytePositionInLine: %d." % (ex.msg, ex.lineno - 1, ex.colno - 1)) from None
    except ValueError as ex:
        raise DotNetError("JsonReaderException", str(ex)) from None


def jget(node, key):
    """`node?[key]`: missing and JSON null are both None; indexing a non-object throws as in .NET."""
    if node is None:
        return None
    if isinstance(node, dict):
        return node.get(key)
    raise DotNetError("InvalidOperationException", "The node must be of type 'JsonObject'.")


def as_array(node):
    """`node?.AsArray()`."""
    if node is None or isinstance(node, list):
        return node
    raise DotNetError("InvalidOperationException", "The node must be of type 'JsonArray'.")


def node_str(node):
    """`node?.ToString()`: strings unquoted, numbers as written, objects/arrays as indented JSON."""
    if node is None or isinstance(node, str):
        return node
    if isinstance(node, (dict, list)):
        return dumps(node, indent=True, relaxed=False)
    return dumps(node)


def get_string(node):
    """`node?.GetValue<string>()`."""
    if node is None or isinstance(node, str):
        return node
    if isinstance(node, (dict, list)):
        raise DotNetError("InvalidOperationException", "The node must be of type 'JsonValue'.")
    kind = ("True" if node else "False") if isinstance(node, bool) else "Number"
    raise DotNetError("InvalidOperationException", "An element of type '%s' cannot be converted to a 'System.String'." % kind)


def _escape_relaxed(c):
    # UnsafeRelaxedJsonEscaping still escapes controls, unassigned/private-use code points, separators other than
    # space, U+FEFF and anything outside the BMP.
    cp = ord(c)
    if cp < 0x20 or cp > 0xFFFF or cp == 0xFEFF:
        return True
    cat = unicodedata.category(c)
    return cat in ("Cc", "Cs", "Co", "Cn", "Zl", "Zp") or (cat == "Zs" and c != " ")


def _escape_default(c):
    return not (0x20 <= ord(c) < 0x7F) or c in "<>&'+`\""


_SHORT = {"\\": "\\\\", "\n": "\\n", "\r": "\\r", "\t": "\\t", "\b": "\\b", "\f": "\\f"}


def _quote(s, relaxed):
    needs = _escape_relaxed if relaxed else _escape_default
    out = ['"']
    for c in s:
        if c in _SHORT:
            out.append(_SHORT[c])
        elif c == '"' and relaxed:
            out.append('\\"')
        elif needs(c):
            cp = ord(c)
            if 0xD800 <= cp <= 0xDFFF:
                out.append("\\uFFFD")
            elif cp > 0xFFFF:
                cp -= 0x10000
                out.append("\\u%04X\\u%04X" % (0xD800 + (cp >> 10), 0xDC00 + (cp & 0x3FF)))
            else:
                out.append("\\u%04X" % cp)
        else:
            out.append(c)
    out.append('"')
    return "".join(out)


def dumps(v, indent=False, relaxed=True, level=0):
    """Utf8JsonWriter: 2-space indentation when `indent`, UnsafeRelaxedJsonEscaping when `relaxed` (else the default
    encoder), doubles in .NET round-trip format. Non-finite computed doubles throw, as System.Text.Json does."""
    if v is None:
        return "null"
    if v is True:
        return "true"
    if v is False:
        return "false"
    if isinstance(v, str):
        return _quote(v, relaxed)
    if isinstance(v, RawFloat):
        return v.raw
    if isinstance(v, int):
        return str(v)
    if isinstance(v, float):
        if not finite(v):
            raise DotNetError("ArgumentException", ".NET number values such as positive and negative infinity cannot be written as valid JSON. "
                              "To make it work when using 'JsonSerializer', consider specifying 'JsonNumberHandling.AllowNamedFloatingPointLiterals' "
                              "(see https://learn.microsoft.com/dotnet/api/system.text.json.serialization.jsonnumberhandling).")
        return f_num(v)
    if isinstance(v, dict):
        items = [_quote(k, relaxed) + (": " if indent else ":") + dumps(x, indent, relaxed, level + 1) for k, x in v.items()]
        return _container("{", "}", items, indent, level)
    if isinstance(v, (list, tuple)):
        return _container("[", "]", [dumps(x, indent, relaxed, level + 1) for x in v], indent, level)
    raise TypeError("cannot serialize %r" % type(v))


def _container(open_, close, items, indent, level):
    if not items:
        return open_ + close
    if not indent:
        return open_ + ",".join(items) + close
    pad = NL + "  " * (level + 1)
    return open_ + pad + ("," + pad).join(items) + NL + "  " * level + close


def file_json(node):
    """Kit.FileJson: indented, relaxed escaping."""
    return dumps(node, indent=True, relaxed=True)


# =============================================================================================
# CLI
# =============================================================================================

USAGE = """usage:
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
exit codes: 0 ok, 1 usage, 2 refused, 3 error / fetch got nothing"""


def run(argv):
    if not argv:
        raise UsageError("missing command")
    a = Args(argv[1:])
    cmd = lower_inv(argv[0])
    if cmd == "edgar":
        cmd_edgar(a)
        return 0
    if cmd == "fetch":
        return cmd_fetch(a)
    if cmd == "config":
        cmd_config(a)
        return 0
    if cmd in ("version", "--version"):
        out_write({"name": "valuekit", "version": VERSION, "runtime": "Python " + platform.python_version(), "rid": _rid()})
        return 0
    commands = {"stockval": cmd_stockval, "facts": cmd_facts, "implied": cmd_implied, "evaluate": cmd_evaluate, "screen": cmd_screen, "portfolio": cmd_portfolio, "retro": cmd_retro, "bars": cmd_bars}
    if cmd in commands:
        commands[cmd](a)
        return 0
    raise UsageError("unknown command '%s'" % argv[0])


def _rid():
    """.NET-style runtime identifier, e.g. linux-x64."""
    system = {"darwin": "osx", "windows": "win"}.get(platform.system().lower(), platform.system().lower())
    machine = platform.machine().lower()
    arch = {"x86_64": "x64", "amd64": "x64", "aarch64": "arm64", "i386": "x86", "i686": "x86"}.get(machine, machine)
    return "%s-%s" % (system, arch)


class Args:
    """`--opt value` (repeatable, last wins for single values; a flag followed by another option or nothing is "true"),
    option names case-insensitive, everything else positional."""

    # Options that never take a value, so `--replace-manual KO` keeps KO positional.
    FLAGS = {"local", "clear", "replace-manual", "no-amendments"}

    def __init__(self, argv):
        self.positional = []
        self._opts = CIDict()
        i = 0
        while i < len(argv):
            if argv[i].startswith("--"):
                key = argv[i][2:]
                if lower_inv(key) not in Args.FLAGS and i + 1 < len(argv) and not argv[i + 1].startswith("--"):
                    i += 1
                    val = argv[i]
                else:
                    val = "true"
                if key not in self._opts:
                    self._opts[key] = []
                self._opts[key].append(val)
            else:
                self.positional.append(argv[i])
            i += 1

    def text(self, k):
        v = self._opts.get(k)
        return v[-1] if v else None

    def all(self, k):
        return self._opts.get(k) or []

    def num(self, k):
        s = self.text(k)
        if s is None:
            return None
        s = s.strip()
        pct = s.endswith("%")
        if pct:
            s = s[:-1]
        d = try_parse_double(s)
        if d is None:
            raise UsageError("--%s: '%s' is not a number" % (k, s))
        return d / 100 if pct else d

    def integer(self, k, default):
        s = self.text(k)
        return default if s is None else parse_int(s)

    def req(self, k):
        v = self.num(k)
        if v is None:
            raise UsageError("--%s is required" % k)
        return v


# =============================================================================================
# Setup helpers: version, ticker lists, stored SEC contact, data-branch fetch
# =============================================================================================

def data_url():
    """Base URL of a data-branch mirror (fundamentals/<T>.fundamentals.json); there is no default, so `fetch` uses SEC EDGAR."""
    u = (os.environ.get("VALUEKIT_DATA_URL") or "").rstrip("/")
    return u or None


def _sec_url(default):
    # VALUEKIT_SEC_URL replaces both SEC hosts (used by the offline tests); VALUEKIT_CACHE_DIR moves the EDGAR cache.
    u = (os.environ.get("VALUEKIT_SEC_URL") or "").rstrip("/")
    return u or default


def sec_www():
    return _sec_url("https://www.sec.gov")


def sec_data():
    return _sec_url("https://data.sec.gov")


def global_config_path():
    return os.environ.get("VALUEKIT_CONFIG") or os.path.join(os.path.expanduser("~"), ".config", "valuekit", "config.json")


def local_config_path():
    return os.path.join(os.getcwd(), "value-work", ".kit", "config.json")


def kit_tickers(a, cmd):
    """Tickers from positional args (comma or space separated) plus --tickers-file (one per line, '#' comments, commas allowed)."""
    raw = list(a.positional)
    tf = a.text("tickers-file")
    if tf is not None:
        if not os.path.isfile(tf):
            raise UsageError("--tickers-file: '%s' not found" % tf)
        raw.extend(line.split("#")[0] for line in read_all_lines(tf))
    tickers = []
    for p in raw:
        for t in re.split(r"[, \t]", p):
            t = upper_inv(t.strip())
            if t and t not in tickers:
                tickers.append(t)
    if not tickers:
        raise UsageError("%s: ticker required (positional or --tickers-file)" % cmd)
    for t in tickers:
        if len(t) > 12 or not all((c.isascii() and c.isalnum()) or c in ".-" for c in t):
            raise UsageError("%s: '%s' is not a valid ticker" % (cmd, t))
    return tickers


def load_config(path):
    if not os.path.isfile(path):
        return {}
    try:
        cfg = parse_json(read_all_text(path))
    except DotNetError as ex:
        if ex.type_name != "JsonReaderException":
            raise
        raise UsageError("%s: invalid JSON (%s) - fix or delete it" % (path, ex)) from None
    if not isinstance(cfg, dict):
        raise UsageError("%s: expected a JSON object" % path)
    return cfg


def sec_user_agent(a):
    """SEC contact, first match wins: --user-agent, SEC_USER_AGENT, ./value-work/.kit/config.json, ~/.config/valuekit/config.json."""
    f = a.text("user-agent")
    if f:
        return checked_ua(f, "--user-agent"), "--user-agent"
    e = os.environ.get("SEC_USER_AGENT")
    if e:
        return checked_ua(e, "SEC_USER_AGENT"), "SEC_USER_AGENT"
    for p in (local_config_path(), global_config_path()):
        c = node_str(load_config(p).get("secUserAgent"))
        if c:
            return checked_ua(c, p), p
    return None, "none"


def checked_ua(ua, origin):
    ua = ua.strip()
    at = ua.rfind("@")
    if at <= 0 or at == len(ua) - 1 or " " not in ua:
        raise UsageError('%s: SEC User-Agent must be a name plus contact email, e.g. "Jane Doe jane@domain.com"' % origin)
    low = ua.lower()
    if "example.com" in low or "your@" in low:
        raise UsageError("%s: '%s' is a placeholder - ask the user for their real name and email" % (origin, ua))
    return ua


def cmd_config(a):
    path = local_config_path() if a.text("local") == "true" else global_config_path()
    if a.text("clear") == "true":
        cfg = load_config(path)
        cfg.pop("secUserAgent", None)
        _save_config(path, cfg)
    elif a.text("sec-user-agent") is not None:
        ua = a.text("sec-user-agent")
        if ua == "true":
            raise UsageError("--sec-user-agent needs a value")
        cfg = load_config(path)
        cfg["secUserAgent"] = checked_ua(ua, "--sec-user-agent")
        _save_config(path, cfg)
    value, source = sec_user_agent(Args([]))
    out_write({
        "status": "ok", "version": VERSION,
        "secUserAgent": value, "secUserAgentSource": source,
        "localConfig": local_config_path(), "globalConfig": global_config_path(),
        "dataUrl": data_url(),
    })


def _save_config(path, cfg):
    create_directory(os.path.dirname(path))
    write_all_text(path, file_json(cfg))


def retry_delay(seconds):
    """Back-off before an SEC/Alpaca retry, scaled by VALUEKIT_RETRY_SCALE (default 1; the tests set 0)."""
    s = try_parse_double((os.environ.get("VALUEKIT_RETRY_SCALE") or "").strip())
    scale = s if s is not None and finite(s) and s >= 0 else 1.0
    time.sleep(seconds * scale)


# --- HTTP (HttpClient equivalents: redirects followed, proxies from the environment)


def http_get(url, headers, timeout):
    """GET returning (status, body bytes) for any HTTP status; transport failures raise HttpRequestException and
    timeouts TaskCanceledException, as HttpClient does. Like HttpClient.Timeout, `timeout` bounds the whole request
    (connect, headers and body), not each socket read."""
    deadline = time.monotonic() + timeout
    req = urllib.request.Request(url, headers=headers)
    try:
        try:
            resp = urllib.request.urlopen(req, timeout=timeout)
        except urllib.error.HTTPError as ex:
            resp = ex  # a non-2xx response: still has a status and a body
        with resp:
            return resp.getcode(), _read_until(resp, deadline, timeout)
    except (socket.timeout, TimeoutError):
        raise _timeout(timeout) from None
    except urllib.error.URLError as ex:
        if isinstance(ex.reason, (socket.timeout, TimeoutError)):
            raise _timeout(timeout) from None
        if isinstance(ex.reason, ConnectionRefusedError):
            p = urllib.parse.urlsplit(url)
            raise DotNetError("HttpRequestException", "Connection refused (%s:%s)" % (p.hostname, p.port or (443 if p.scheme == "https" else 80))) from None
        raise DotNetError("HttpRequestException", str(getattr(ex.reason, "strerror", None) or ex.reason)) from None
    except http.client.HTTPException as ex:  # malformed or cut-off responses; not OSErrors (except RemoteDisconnected)
        raise DotNetError("HttpRequestException", _http_exception_message(ex)) from None
    except OSError as ex:
        raise DotNetError("HttpRequestException", ex.strerror or str(ex)) from None


def _read_until(resp, deadline, timeout):
    """Reads the body in chunks, shrinking the socket timeout so the whole request finishes by `deadline`."""
    sock, node = None, resp
    for _ in range(4):  # HTTPError -> HTTPResponse -> BufferedReader -> SocketIO._sock
        node = getattr(node, "fp", None) or getattr(node, "raw", None)
        sock = getattr(node, "_sock", None)
        if node is None or sock is not None:
            break
    chunks = []
    while True:
        left = deadline - time.monotonic()
        if left <= 0:
            raise _timeout(timeout)
        if sock is not None and sock.fileno() != -1:  # -1: the body is complete and the connection closed
            sock.settimeout(left)
        chunk = resp.read1(65536)  # whatever one receive returns: read() would wait for the whole amount
        if not chunk:
            break
        chunks.append(chunk)
    # read(amt) reports a body cut short by returning b"" early instead of raising: check what Content-Length promised.
    hr = resp if isinstance(resp, http.client.HTTPResponse) else getattr(resp, "fp", None)
    left = getattr(hr, "length", None)
    if isinstance(left, int) and left > 0:
        raise http.client.IncompleteRead(b"".join(chunks), left)
    return b"".join(chunks)


def _http_exception_message(ex):
    """HttpClient's wording for the same failures."""
    if isinstance(ex, http.client.IncompleteRead):
        return "Error while copying content to a stream."
    if isinstance(ex, http.client.RemoteDisconnected):
        return "An error occurred while sending the request."
    if isinstance(ex, http.client.BadStatusLine):
        return "Received an invalid status line: '%s'." % str(ex.line if hasattr(ex, "line") else ex).strip()
    return "%s: %s" % (type(ex).__name__, ex)


def _timeout(seconds):
    return DotNetError("TaskCanceledException", "The request was canceled due to the configured HttpClient.Timeout of %d seconds elapsing." % seconds)


def body_text(body):
    return body.decode("utf-8-sig", errors="replace")


def cmd_fetch(a):
    """Fundamentals for the skills from SEC EDGAR, or first from a data-branch mirror when VALUEKIT_DATA_URL is set (EDGAR
    then fills tickers missing there or older than --max-age-days). A hand-built file ("source": "manual") is kept, never
    overwritten or renamed, unless --replace-manual; *.amendments.json files are never read or written."""
    tickers = kit_tickers(a, "fetch")
    out_dir = a.text("out-dir") or os.path.join("value-work", "fundamentals")
    source = lower_inv(a.text("source") or "auto")
    if source not in ("auto", "data", "edgar"):
        raise UsageError("--source must be auto, data or edgar")
    max_age_days = a.integer("max-age-days", 10)
    years = a.integer("years", 10)
    ua_arg = a.text("user-agent")
    if ua_arg:
        checked_ua(ua_arg, "--user-agent")  # a bad command-line value is a usage error, not a per-ticker failure
    base_url = data_url()
    if source == "data" and base_url is None:
        raise UsageError("--source data needs VALUEKIT_DATA_URL (base URL of a data-branch mirror); without it use --source auto or edgar")
    replace_manual = a.text("replace-manual") == "true"
    create_directory(out_dir)

    results = []
    pending = []
    for t in tickers:
        path = os.path.join(out_dir, "%s.fundamentals.json" % t)
        if not replace_manual and _is_manual(path):
            results.append(kept_manual(t, path))
        else:
            pending.append(t)
    need_edgar = []  # (ticker, why)
    if source == "edgar":
        need_edgar.extend((t, "--source edgar") for t in pending)
    elif base_url is None:
        need_edgar.extend((t, "no data branch configured (VALUEKIT_DATA_URL unset)") for t in pending)
    else:
        for t in pending:
            try:
                why = _try_data_branch(base_url, t, out_dir, max_age_days, results)
            except UsageError:
                raise
            except Exception as ex:  # noqa: BLE001 - e.g. the copy cannot be written: try EDGAR, as for any unusable copy
                why = "data branch copy unusable (%s)" % reason_of(ex)
            if why is not None:
                need_edgar.append((t, why))

    if need_edgar:
        # Failures from here on (stored SEC contact unusable, SEC unreachable or refusing) cost only the tickers still
        # missing: the rows already fetched are kept and reported.
        ua, ua_error = None, None
        if source != "data":
            try:
                ua = sec_user_agent(a)[0]
            except Exception as ex:  # noqa: BLE001 - an invalid SEC_USER_AGENT or config file
                ua_error = describe(ex)
        if ua_error is not None:
            for t, why in need_edgar:
                results.append({"ticker": t, "status": "error", "reason": "SEC contact unusable: " + ua_error, "dataBranch": why})
        elif ua is None:
            for t, why in need_edgar:
                results.append({
                    "ticker": t, "status": "missing" if source == "data" else "needs-sec-contact", "dataBranch": why,
                    "reason": "data branch copy unusable (see dataBranch) and --source data rules out EDGAR" if source == "data" else
                    "not on the data branch and no SEC contact stored: ask the user for name + email, then `valuekit config --sec-user-agent \"Name email\"`",
                })
        else:
            try:
                edgar = edgar_fetch_many([t for t, _ in need_edgar], ua, years, out_dir)
            except UsageError:
                raise
            except Exception as ex:  # noqa: BLE001 - e.g. company_tickers.json could not be fetched
                edgar = [{"ticker": t, "status": "error", "reason": "EDGAR unavailable: " + describe(ex)} for t, _ in need_edgar]
            for r in edgar:
                r["dataBranch"] = next(why for t, why in need_edgar if t == r["ticker"])
                results.append(r)

    # keep the caller's ticker order
    ordered = [next(r for r in results if node_str(r["ticker"]) == t) for t in tickers]
    for r in ordered:
        if r["status"] not in ("ok", "kept-manual"):
            _set_aside_previous(r, out_dir)
    ok = sum(1 for r in ordered if r["status"] in ("ok", "kept-manual"))
    out_write({
        "status": "ok" if ok == len(tickers) else "failed" if ok == 0 else "partial",
        "outDir": out_dir, "ok": ok, "requested": len(tickers), "results": ordered,
    })
    return 3 if ok == 0 else 0


def _set_aside_previous(row, out_dir):
    """A failed ticker must not leave an older file where `screen` would silently pick it up: rename it to .stale.
    A manual file (only reached with --replace-manual) is hand work and stays where it is."""
    path = os.path.join(out_dir, "%s.fundamentals.json" % node_str(row["ticker"]))
    if not os.path.isfile(path):
        return
    if _is_manual(path):
        row["previousFile"] = "kept %s: manual fundamentals file, not renamed" % path
        return
    try:
        os.replace(path, path + ".stale")
        row["previousFile"] = "renamed to %s.stale" % path
    except OSError as ex:
        e = _io_error(ex, path)
        row["previousFile"] = "could not rename %s (%s: %s) - delete it before screening" % (path, e.type_name, e)


def kept_manual(ticker, path):
    return {"ticker": ticker, "status": "kept-manual", "file": path,
            "reason": "manual fundamentals file kept; delete it or pass --replace-manual to refetch"}


def _is_manual(path):
    """A fundamentals file built by hand (top-level "source": "manual"); unreadable or invalid files are not manual."""
    if not os.path.isfile(path):
        return False
    try:
        n = parse_json(read_all_text(path))
    except Exception:  # noqa: BLE001 - JsonException / IOException in C#: not a manual file
        return False
    src = n.get("source") if isinstance(n, dict) else None
    return isinstance(src, str) and lower_inv(src) == "manual"


def _same_ticker(a, b):
    """Tickers as SEC and the data branch write them (BRK-B) or as users do (BRK.B): dots and dashes are the same."""
    return upper_inv(a.replace(".", "-")) == upper_inv(b.replace(".", "-"))


def _try_data_branch(base_url, ticker, out_dir, max_age_days, results):
    """Returns None when the file was written, otherwise why the data branch could not be used."""
    url = "%s/fundamentals/%s.fundamentals.json" % (base_url, ticker.replace(".", "-"))
    try:
        status, body = http_get(url, {"User-Agent": "valuekit/" + VERSION}, 30)
    except DotNetError as ex:
        if ex.type_name not in ("HttpRequestException", "TaskCanceledException"):
            raise
        return "data branch unreachable (%s: %s)" % (ex.type_name, ex)
    if status == 404:
        return "not on data branch (404)"
    if not 200 <= status < 300:
        return "data branch HTTP %d" % status

    try:
        n = parse_json(body_text(body))
    except DotNetError as ex:
        if ex.type_name != "JsonReaderException":
            raise
        return "data branch file is not valid JSON"
    if not isinstance(n, dict):
        return "data branch file is not a JSON object"
    tk = node_str(jget(n, "ticker"))
    if tk is None or not _same_ticker(tk, ticker):
        return "data branch file has the wrong or no ticker"
    if not isinstance(n.get("years"), list) or not n["years"]:
        return "data branch file has no years"
    fa = node_str(n.get("fetchedAt"))
    fetched = None if fa is None else try_parse_date(fa, utc=True)
    if fetched is None:
        return "data branch file has no fetchedAt"
    age = total_days(_utcnow() - fetched)
    if age > max_age_days:
        return "data branch copy is %s days old (max %s)" % (f_fixed(age, 0), f_fixed(float(max_age_days), 0))

    path = os.path.join(out_dir, "%s.fundamentals.json" % ticker)
    write_all_text(path, file_json(n))
    results.append({
        "ticker": ticker, "status": "ok", "source": "data-branch", "file": path, "fetchedAt": fa,
        "years": len(n["years"]),
        "notes": n["notes"] if isinstance(n.get("notes"), list) else [],
    })
    return None


# =============================================================================================
# Data model
# =============================================================================================


class K:
    REVENUE, GROSS_PROFIT, OPERATING_INCOME = "revenue", "grossProfit", "operatingIncome"
    NET_INCOME, UNUSUAL_ITEMS, DIVIDENDS_PAID, BUYBACKS = "netIncome", "unusualItems", "dividendsPaid", "buybacks"
    SHARE_ISSUANCE, TOTAL_ASSETS, CURRENT_ASSETS = "shareIssuance", "totalAssets", "currentAssets"
    CURRENT_LIABILITIES, TOTAL_LIABILITIES, EQUITY = "currentLiabilities", "totalLiabilities", "equity"
    RETAINED_EARNINGS, CASH, TOTAL_DEBT, LONG_TERM_DEBT = "retainedEarnings", "cash", "totalDebt", "longTermDebt"
    INTEREST_EXPENSE, CFO, CAPEX, RECEIVABLES, PPE = "interestExpense", "cfo", "capex", "receivables", "ppe"
    DEPRECIATION, SGA, SHARES_DILUTED = "depreciation", "sga", "sharesDiluted"
    SHARE_BASED_COMP = "shareBasedCompensation"

    ALL = [
        REVENUE, GROSS_PROFIT, OPERATING_INCOME, NET_INCOME, UNUSUAL_ITEMS, DIVIDENDS_PAID, BUYBACKS, SHARE_ISSUANCE,
        TOTAL_ASSETS, CURRENT_ASSETS, CURRENT_LIABILITIES, TOTAL_LIABILITIES, EQUITY, RETAINED_EARNINGS, CASH, TOTAL_DEBT,
        LONG_TERM_DEBT, INTEREST_EXPENSE, CFO, CAPEX, SHARE_BASED_COMP, RECEIVABLES, PPE, DEPRECIATION, SGA, SHARES_DILUTED,
    ]

    # Cash-flow lines carried for the months since the latest fiscal year (`interim`).
    INTERIM = [CFO, CAPEX, SHARE_BASED_COMP]

    # Fields whose absence lowers data-completeness confidence.
    CORE = [
        REVENUE, OPERATING_INCOME, NET_INCOME, EQUITY, TOTAL_ASSETS, TOTAL_LIABILITIES, TOTAL_DEBT, CASH, CFO, CAPEX, DIVIDENDS_PAID, SHARES_DILUTED,
    ]


class Year:
    def __init__(self, fy="", end=None):
        self.fy = fy
        self.end = end
        self.accn = None  # accession of the company's first 10-K that reported this fiscal year (seasoning rule)
        self.added_by_amendment = False  # year created by an amendment: never counts toward the method-scope track record
        self.v = {}

    def __getitem__(self, k):
        return self.v.get(k)

    def __setitem__(self, k, value):
        self.v[k] = value


class Interim:
    """Cash-flow lines from the newest 10-Q: the months since the latest fiscal year end (current) and the same months a
    year earlier (prior). Fiscal year + current - prior = trailing twelve months."""

    def __init__(self, start=None, end=None):
        self.start = start
        self.end = end
        self.current = {}
        self.prior = {}

    def to_json(self):
        return {
            "start": None if self.start is None else ymd(self.start), "end": ymd(self.end),
            "current": {k: self.current.get(k) for k in K.INTERIM},
            "prior": {k: self.prior.get(k) for k in K.INTERIM},
        }


class Fundamentals:
    def __init__(self):
        self.ticker = self.name = self.source = ""
        self.currency = "USD"
        self.cik = self.sic_description = self.fetched_at = None
        self.sic = None
        self.is_financial = False
        self.shares_outstanding = None
        self.years = []  # ascending by fiscal year
        self.interim = None  # Interim, or None when no 10-Q follows the latest fiscal year
        self.notes = []
        self.amendments = []  # applied amendments: {fy, field, from, to, source, date}

    @property
    def is_manual(self):
        return lower_inv(self.source) == "manual"

    @staticmethod
    def load(path):
        n = parse_json(read_all_text(path))
        if n is None:
            raise UsageError("%s: empty JSON" % path)
        f = Fundamentals()
        ticker = get_string(jget(n, "ticker"))
        f.ticker = ticker if ticker is not None else _ticker_from_file_name(path)
        f.name = get_string(jget(n, "name")) or ""
        f.cik = node_str(jget(n, "cik"))
        cur = get_string(jget(n, "currency"))
        f.currency = "USD" if cur is None else cur
        f.source = get_string(jget(n, "source")) or ""
        f.fetched_at = node_str(jget(n, "fetchedAt"))
        f.sic = j_int(jget(n, "sic"))
        f.sic_description = node_str(jget(n, "sicDescription"))
        fin = j_bool(jget(n, "isFinancial"), "isFinancial")
        f.is_financial = False if fin is None else fin
        f.shares_outstanding = j_num(jget(n, "sharesOutstanding"))
        notes = jget(n, "notes")
        if isinstance(notes, list):
            for x in notes:
                if x is None:
                    raise null_ref()
                f.notes.append(node_str(x))
        for y in as_array(jget(n, "years")) or []:
            if y is None:
                continue
            fy = node_str(jget(y, "fy"))
            yr = Year("" if fy is None else fy)
            yr.accn = node_str(jget(y, "accn"))
            e = node_str(jget(y, "end"))
            end = None if e is None else try_parse_date(e, utc=True)
            fy_num = try_parse_int(yr.fy)
            if end is not None:
                yr.end = end
            elif fy_num is not None and 1900 < fy_num < 2200:
                yr.end = _dt.datetime(fy_num, 12, 31)
                why = "missing" if jget(y, "end") is None else "'%s' unparseable" % e
                f.notes.append("FY%s: 'end' %s - assumed %d-12-31 for ordering and staleness checks" % (yr.fy, why, fy_num))
            else:
                f.notes.append("year '%s': no usable 'end' date or numeric 'fy' - ordering and staleness cannot be checked" % yr.fy)
            for k in K.ALL:
                yr[k] = j_num(jget(y, k))
                if unparseable(jget(y, k)):
                    f.notes.append("FY%s: %s value '%s' is not a number and was ignored - fix the input" % (yr.fy, k, node_str(jget(y, k))))
            f.years.append(yr)
        f.years.sort(key=lambda y: (y.end or MIN_DATE, y.fy))
        f.interim = _load_interim(jget(n, "interim"), f.notes)
        return f

    def to_json(self):
        years = []
        for y in self.years:
            o = {"fy": y.fy, "end": None if y.end is None else ymd(y.end), "accn": y.accn}
            for k in K.ALL:
                o[k] = y[k]
            years.append(o)
        return {
            "ticker": self.ticker, "name": self.name, "cik": self.cik, "sic": self.sic, "sicDescription": self.sic_description,
            "isFinancial": self.is_financial, "currency": self.currency, "sharesOutstanding": self.shares_outstanding,
            "source": self.source, "fetchedAt": self.fetched_at,
            "notes": list(self.notes),
            "years": years,
            "interim": None if self.interim is None else self.interim.to_json(),
        }


def _load_interim(n, notes):
    if not isinstance(n, dict):
        return None

    def date(key):
        s = node_str(jget(n, key))
        return None if s is None else try_parse_date(s, utc=True)

    it = Interim(date("start"), date("end"))
    if it.end is None:
        notes.append("interim: no usable 'end' date - ignored")
        return None
    for name, part in (("current", it.current), ("prior", it.prior)):
        o = n.get(name)
        for k in K.INTERIM:
            x = o.get(k) if isinstance(o, dict) else None
            part[k] = j_num(x)
            if unparseable(x):
                notes.append("interim.%s.%s value '%s' is not a number and was ignored - fix the input" % (name, k, node_str(x)))
    return it


# --- <T>.amendments.json: hand-entered or researched per-year values, kept apart from the fetched fundamentals file (which
# a later fetch replaces) and applied at run time by `evaluate` and `screen`. Each entry needs a source and a date; a fiscal
# year missing from the fundamentals is refused, except in a manual fundamentals file, which gains the year.

# Field "end" carries a date (end); every other field a number or None (value).
AmendmentEntry = namedtuple("AmendmentEntry", "index fy field value end source date")
AmendmentDoc = namedtuple("AmendmentDoc", "path ticker entries")


def amendments_option(a):
    """--no-amendments: off; --amendments file|dir: there; neither: beside each fundamentals file. Returns (off, arg)."""
    off = a.text("no-amendments") == "true"
    arg = a.text("amendments")
    if off and arg is not None:
        raise UsageError("--amendments and --no-amendments cannot be combined")
    if arg == "true":
        raise UsageError("--amendments needs a file or directory")
    if arg is not None and not os.path.isdir(arg) and not os.path.isfile(arg):
        raise UsageError("--amendments: '%s' not found" % arg)
    return off, arg


def amendments_path_for(fundamentals_path, ticker, arg):
    """The amendments file for one fundamentals file, or None when there is none. KO.fundamentals.json pairs with
    KO.amendments.json; any other file name with <ticker>.amendments.json."""
    suffix = ".fundamentals.json"
    name = os.path.basename(fundamentals_path)
    name = (name[:-len(suffix)] if name.lower().endswith(suffix) else ticker) + ".amendments.json"
    if arg is not None and not os.path.isdir(arg):
        return arg
    p = os.path.join(arg if arg is not None else os.path.dirname(fundamentals_path), name)
    return p if os.path.isfile(p) else None


def is_amendments_file(path):
    return path.lower().endswith(".amendments.json")


def load_amendments(path):
    """Reads and validates a file; any malformed entry is a usage error naming it."""
    try:
        n = parse_json(read_all_text(path))
    except DotNetError as ex:
        if ex.type_name != "JsonReaderException":
            raise
        raise UsageError("%s: invalid JSON (%s)" % (path, ex)) from None
    if not isinstance(n, dict):
        raise UsageError('%s: expected a JSON object {"ticker": ..., "amendments": [...]}' % path)
    ticker = (node_str(n.get("ticker")) or "").strip()
    if not ticker:
        raise UsageError('%s: "ticker" is required' % path)
    arr = n.get("amendments")
    if not isinstance(arr, list):
        raise UsageError('%s: "amendments" must be an array' % path)
    entries = []
    for i, e in enumerate(arr):
        where = "%s: amendments[%d]" % (path, i)
        if not isinstance(e, dict):
            raise UsageError("%s must be an object" % where)
        fy = (node_str(e.get("fy")) or "").strip()
        if not fy:
            raise UsageError('%s: "fy" is required' % where)
        field = node_str(e.get("field"))
        if field is None or (field != "end" and field not in K.ALL):
            raise UsageError('%s (FY%s): "field" must be end or one of %s' % (where, fy, ", ".join(K.ALL)))
        where = "%s: amendments[%d] (FY%s %s)" % (path, i, fy, field)
        if "value" not in e:
            raise UsageError('%s: "value" is required (null blanks the value)' % where)
        value = end = None
        if field == "end":
            # Parsed as Fundamentals.load parses a year's end.
            es = node_str(e["value"])
            end = None if es is None else try_parse_date(es, utc=True)
            if end is None:
                raise UsageError("%s: value '%s' is not a date (use yyyy-MM-dd; an end cannot be blanked)" % (where, es or ""))
        elif e["value"] is not None:
            value = j_num(e["value"])
            if value is None:
                raise UsageError("%s: value '%s' is not a number" % (where, node_str(e["value"])))
        source = (node_str(e.get("source")) or "").strip()
        if not source:
            raise UsageError('%s: "source" is required (the filing, page or URL the value comes from)' % where)
        date = (node_str(e.get("date")) or "").strip()
        if not date:
            raise UsageError('%s: "date" is required (yyyy-MM-dd the value was recorded)' % where)
        if try_parse_date(date, utc=True) is None:
            raise UsageError("%s: date '%s' is not a date (use yyyy-MM-dd)" % (where, date))
        entries.append(AmendmentEntry(i, fy, field, value, end, source, date))
    return AmendmentDoc(path, ticker, entries)


def amendments_for(doc, f):
    return _same_ticker(doc.ticker, f.ticker)


def apply_amendments(f, doc):
    """Applies every entry in file order (a later entry for the same value wins; both are listed). A fiscal year the file
    lacks is a refusal, checked before anything changes; a manual file gains the year instead."""
    if not amendments_for(doc, f):
        raise UsageError("%s: ticker '%s' does not match the fundamentals ticker '%s'" % (doc.path, doc.ticker, f.ticker))
    if not f.is_manual:
        for e in doc.entries:
            if all(y.fy != e.fy for y in f.years):
                raise Refusal("%s: %s: amendments[%d] FY%s matches no fiscal year (FY%s); fix the amendment - only a manual "
                              'fundamentals file ("source": "manual") can gain years' % (f.ticker, doc.path, e.index, e.fy, ", FY".join(y.fy for y in f.years)))
    for e in doc.entries:
        yr = next((y for y in f.years if y.fy == e.fy), None)
        if yr is None:
            yr = Year(e.fy)
            yr.added_by_amendment = True
            end_amended = any(x.fy == e.fy and x.field == "end" for x in doc.entries)  # then the end comes from that entry
            fy_num = try_parse_int(e.fy)
            if not end_amended and fy_num is not None and 1900 < fy_num < 2200:
                yr.end = _dt.datetime(fy_num, 12, 31)
                f.notes.append("FY%s: added by amendment - 'end' assumed %d-12-31" % (e.fy, fy_num))
            elif not end_amended:
                f.notes.append("year '%s': added by amendment with no numeric fy - ordering and staleness cannot be checked" % e.fy)
            f.years.append(yr)
            f.years.sort(key=lambda y: (y.end or MIN_DATE, y.fy))
        if e.end is not None:
            f.amendments.append({"fy": e.fy, "field": e.field, "from": None if yr.end is None else ymd(yr.end), "to": ymd(e.end),
                                 "source": e.source, "date": e.date})
            yr.end = e.end
            f.years.sort(key=lambda y: (y.end or MIN_DATE, y.fy))
            continue
        f.amendments.append({"fy": e.fy, "field": e.field, "from": yr[e.field], "to": e.value, "source": e.source, "date": e.date})
        yr[e.field] = e.value


def amendments_warning(f):
    n = len(f.amendments)
    return "1 amended value (not SEC data)" if n == 1 else "%d amended values (not SEC data)" % n


def amendments_json(f):
    return [dict(x) for x in f.amendments]


def _ticker_from_file_name(path):
    """"AAPL.fundamentals.json" -> "AAPL" (the naming used by fetch/edgar); any other file loses only its extension."""
    suffix = ".fundamentals.json"
    name = os.path.basename(path)
    if name.lower().endswith(suffix):
        stem = name[: -len(suffix)]
    else:
        stem = name[: name.rfind(".")] if "." in name else name
    return upper_inv(stem)


def j_num(n):
    if n is None or isinstance(n, bool):
        return None
    if isinstance(n, (int, float)):
        try:
            d = float(n)
        except OverflowError:
            return None
        return d if finite(d) else None
    if isinstance(n, str):
        return parse_loose(n)
    return None


def parse_loose(s):
    """Accepts "1,234.5", "$12", "(5)" (accounting negative), "12%" (-> 0.12), "1.2e9". Returns None when unparseable."""
    s = s.strip()
    if not s:
        return None
    neg = s.startswith("(") and s.endswith(")")
    if neg:
        s = s[1:-1]
    pct = s.endswith("%")
    s = s.replace(",", "").replace("$", "").replace("%", "").strip()
    d = try_parse_double(s)
    if not finite(d):
        return None
    if pct:
        d /= 100
    return -d if neg else d


def unparseable(n):
    """True when a value is present (not null/empty) but does not parse as a number."""
    return isinstance(n, str) and n.strip() != "" and parse_loose(n) is None


def j_bool(n, field):
    if n is None:
        return None
    if isinstance(n, bool):
        return n
    if isinstance(n, str) and n.strip().lower() in ("true", "false"):
        return n.strip().lower() == "true"
    raise UsageError("'%s' must be true or false" % field)


def j_int(n):
    d = j_num(n)
    if d is None:
        return None
    return max(-2 ** 31, min(2 ** 31 - 1, int(d)))  # (int)d saturates in .NET


def j_str(n):
    return node_str(n)


def load_opt(path):
    return None if path is None else parse_json(read_all_text(path))


def unwrap(n):
    """Alpaca MCP responses are often wrapped: {"_alpaca_mcp_security":..., "data": {...}}. Unwrap once."""
    return n["data"] if isinstance(n, dict) and isinstance(n.get("data"), dict) else n


def coalesce(*xs):
    for x in xs:
        if x is not None:
            return x
    return None


def out_write(o):
    sys.stdout.write(dumps(o, indent=True, relaxed=True) + NL)


def R(x, dp=4):
    """Out.R: round for output; non-finite becomes null."""
    return cs_round(x, dp) if finite(x) else None


# =============================================================================================
# Statistics
# =============================================================================================


def median(xs):
    a = sorted(xs)
    if not a:
        return None
    n = len(a)
    return a[n // 2] if n % 2 == 1 else (a[n // 2 - 1] + a[n // 2]) / 2


def stdev(xs):
    if len(xs) < 2:
        return NAN
    m = mean_of(xs)
    return math.sqrt(total((x - m) * (x - m) for x in xs) / (len(xs) - 1))


def cv(xs):
    if len(xs) < 2:
        return None
    m = mean_of(xs)
    return None if abs(m) < 1e-12 else stdev(xs) / abs(m)


def slope(ys):
    """Least-squares slope per period."""
    n = len(ys)
    if n < 2:
        return None
    mx, my, num, den = (n - 1) / 2.0, mean_of(ys), 0.0, 0.0
    for i in range(n):
        num += (i - mx) * (ys[i] - my)
        den += (i - mx) * (i - mx)
    return num / den


def cagr(first, last, years):
    if first is not None and first > 0 and last is not None and last > 0 and years > 0:
        return pow_(last / first, 1 / years) - 1
    return None


def clamp(x, lo, hi):
    return cmax(lo, cmin(hi, x))


def pmap(x, *pts):
    """Piecewise-linear map through (x,y) points, clamped at the ends. Points must be sorted by x."""
    if x <= pts[0][0]:
        return pts[0][1]
    for i in range(1, len(pts)):
        if x <= pts[i][0]:
            return pts[i - 1][1] + (x - pts[i - 1][0]) / (pts[i][0] - pts[i - 1][0]) * (pts[i][1] - pts[i - 1][1])
    return pts[-1][1]


def bisect(f, lo, hi, iterations=200):
    flo, fhi = f(lo), f(hi)
    if flo != flo or fhi != fhi or sign(flo) == sign(fhi):
        return None
    for _ in range(iterations):
        mid = (lo + hi) / 2
        fm = f(mid)
        if sign(fm) == sign(flo):
            lo, flo = mid, fm
        else:
            hi = mid
    return (lo + hi) / 2


def avg(*xs):
    v = [x for x in xs if x is not None]
    return None if not v else mean_of(v)


def is_pos(x):
    """`x is > 0` on a nullable."""
    return x is not None and x > 0


# =============================================================================================
# Core analytics shared by evaluate and screen
# =============================================================================================

YearMetrics = namedtuple("YearMetrics", "fy nroe payout equity_per_share roic debt_to_equity interest_cover fcf gross_margin operating_margin normalised_earnings")

REVIEW_YEARS = 5  # McNiven's recommended review period.


def per_year(f, payout_includes_buybacks):
    res = []
    for i, y in enumerate(f.years):
        prev = f.years[i - 1] if i > 0 else None
        ni, eq = y[K.NET_INCOME], y[K.EQUITY]
        # Normalised ROE: earnings net of after-tax unusual items over average equity.
        norm_ni = ni - (y[K.UNUSUAL_ITEMS] or 0) if ni is not None else None
        pe = prev[K.EQUITY] if prev is not None else None
        avg_eq = ((eq + pe) / 2 if pe is not None else eq) if eq is not None else None
        nroe = norm_ni / avg_eq if norm_ni is not None and is_pos(avg_eq) else None

        bb, iss = y[K.BUYBACKS], y[K.SHARE_ISSUANCE]

        def net_buyback(b):
            return cmax(0, abs(b) - abs(iss or 0))

        if y[K.DIVIDENDS_PAID] is not None:
            dist = abs(y[K.DIVIDENDS_PAID]) + (net_buyback(bb or 0) if payout_includes_buybacks else 0)
        elif payout_includes_buybacks and bb is not None:
            dist = net_buyback(bb)
        else:
            dist = None
        payout = clamp(dist / norm_ni, 0, 1) if dist is not None and is_pos(norm_ni) else None

        sh = y[K.SHARES_DILUTED]
        eps = eq / sh if eq is not None and is_pos(sh) else None
        invested_cap = eq + (y[K.TOTAL_DEBT] or 0) - (y[K.CASH] or 0) if eq is not None else None
        ebit, rev = y[K.OPERATING_INCOME], y[K.REVENUE]
        roic = ebit * (1 - 0.21) / invested_cap if ebit is not None and is_pos(invested_cap) else None
        de = y[K.TOTAL_DEBT] / eq if y[K.TOTAL_DEBT] is not None and is_pos(eq) else None
        ic = ebit / y[K.INTEREST_EXPENSE] if ebit is not None and is_pos(y[K.INTEREST_EXPENSE]) else None
        fcf = y[K.CFO] - abs(y[K.CAPEX]) if y[K.CFO] is not None and y[K.CAPEX] is not None else None
        gm = y[K.GROSS_PROFIT] / rev if y[K.GROSS_PROFIT] is not None and is_pos(rev) else None
        om = ebit / rev if ebit is not None and is_pos(rev) else None
        res.append(YearMetrics(y.fy, nroe, payout, eps, roic, de, ic, fcf, gm, om, norm_ni))
    return res


def last(xs, n):
    return take_last([x for x in xs if x is not None], n)


def shares_for_valuation(f):
    if is_pos(f.shares_outstanding):
        return f.shares_outstanding
    return f.years[-1][K.SHARES_DILUTED] if f.years else None


SHARES_NOTE = "sharesOutstanding: "  # how every note about the share count starts, so screen can repeat it


def share_count_warnings(f):
    """What edgar noted about the share count; for a file without such a note (hand-filled, or fetched before valuekit
    checked the count), a warning when the count is far from the latest year's diluted shares."""
    noted = [x for x in f.notes if x is not None and x.startswith(SHARES_NOTE)]
    if noted:
        return noted
    d = f.years[-1][K.SHARES_DILUTED] if f.years else None
    if not is_pos(f.shares_outstanding) or not is_pos(d) or 2 / 3.0 <= f.shares_outstanding / d <= 1.5:
        return []
    return [SHARES_NOTE + "%s is %s times the latest fiscal year's diluted shares (%s). A split or share issue since then explains that; "
            "otherwise the count is out of date or covers one share class, and every per-share value is wrong - check the latest filing or re-fetch"
            % (f_num(f.shares_outstanding), f_fixed(f.shares_outstanding / d, 2), f_num(d))]


# Where the owner-earnings DCF starts. value = cfo - |capex| - share-based pay (sbc, None when unknown).
OwnerEarnings = namedtuple("OwnerEarnings", "period end cfo capex sbc value")
TRAILING, FISCAL_YEAR = "trailing twelve months", "fiscal year"


def owner_earnings(f, warnings):
    """The latest twelve months of free cash flow less share-based pay: fiscal year + interim - the same months a year
    earlier, or the latest fiscal year when there is no usable interim. None when cfo or capex is missing."""
    ly, it = f.years[-1], f.interim

    def fiscal(k):
        v = ly[k]
        return None if v is None else v if k == K.CFO else abs(v)

    def trailing(k):
        y, c, p = fiscal(k), it.current.get(k), it.prior.get(k)
        if y is None or c is None or p is None:
            return None
        return y + c - p if k == K.CFO else y + abs(c) - abs(p)

    period, end, cfo, capex, sbc = FISCAL_YEAR, ly.end, fiscal(K.CFO), fiscal(K.CAPEX), fiscal(K.SHARE_BASED_COMP)
    if it is not None and ly.end is not None and 0 < total_days(it.end - ly.end) <= 300:
        if trailing(K.CFO) is not None and trailing(K.CAPEX) is not None:
            period, end, cfo, capex = TRAILING, it.end, trailing(K.CFO), trailing(K.CAPEX)
            if trailing(K.SHARE_BASED_COMP) is not None:
                sbc = trailing(K.SHARE_BASED_COMP)
            elif sbc is not None:
                warnings.append("interim shareBasedCompensation incomplete: the FY%s figure is deducted from trailing free cash flow" % ly.fy)
        else:
            warnings.append("interim cfo or capex incomplete: the owner-earnings DCF starts from FY%s" % ly.fy)
    if cfo is None or capex is None:
        warnings.append("owner-earnings DCF not computed: cfo or capex missing for the latest fiscal year")
        return None
    if sbc is None:
        warnings.append("shareBasedCompensation missing: owner earnings are not reduced by share-based pay, which overstates them - "
                        "re-fetch with `valuekit edgar` or fill it from the cash-flow statement")
    return OwnerEarnings(period, end, cfo, capex, sbc, cfo - capex - (sbc or 0))


SCOPE_MIN_YEARS = 3  # fiscal years with net income and equity, and own 10-K filings, that StockVal needs


def method_scope(f):
    """StockVal's scope, shared by screen and evaluate: returns (reasons, warning). Any reason puts the company
    out-of-method (not rated, not valued). Missing data fails, a loss does not: signs are the value gates' business."""
    window = take_last(f.years, REVIEW_YEARS)
    reasons = []
    added = sum(1 for y in window if y.added_by_amendment)
    reported = sum(1 for y in window if not y.added_by_amendment and y[K.NET_INCOME] is not None and y[K.EQUITY] is not None)
    if reported < SCOPE_MIN_YEARS:
        reason = ("track record: only %d of the last %d fiscal years report both net income and equity (%d required)"
                  % (reported, len(window), SCOPE_MIN_YEARS))
        if added:
            reason += "; %d year(s) added by amendments do not count toward the %d-year track record" % (added, SCOPE_MIN_YEARS)
        reasons.append(reason)
    # Seasoning: a first 10-K carries comparative years, but they are one filing. Count distinct first-10-K accessions.
    filings = len(set(y.accn for y in window if y.accn))
    missing = [y.fy for y in window if not y.accn and not y.added_by_amendment]
    warning = None
    if filings < SCOPE_MIN_YEARS and missing:
        warning = ("seasoning not checked: 'accn' (accession of the first 10-K reporting the year) is missing for FY%s - "
                   "re-fetch with `valuekit edgar` or fill it from the filings" % ", FY".join(missing))
    elif filings < SCOPE_MIN_YEARS and window:
        reasons.append("seasoning: the last %d fiscal years come from only %d of the company's own 10-K filings "
                       "(%d required; comparative years in a first 10-K do not count)" % (len(window), filings, SCOPE_MIN_YEARS))
    return reasons, warning


def roic_mode(f):
    """The shared ROIC-fallback trigger: the latest equity is reported but too thin for NROE - zero or negative, or for
    non-financials 10% of assets or less (banks and insurers run on thin equity by design). Missing equity is not
    'too small': too few years with equity is a method-scope question."""
    eq = f.years[-1][K.EQUITY] if f.years else None
    if eq is None:
        return False
    if eq <= 0:
        return True
    ta = f.years[-1][K.TOTAL_ASSETS]
    return not f.is_financial and is_pos(ta) and eq / ta <= 0.10


def equity_per_share(f):
    eq = f.years[-1][K.EQUITY] if f.years else None
    s = shares_for_valuation(f)
    return eq / s if eq is not None and is_pos(s) else None


def stock_val(equity_ps, apc, rr, payout, gross_up=1.0):
    """McNiven StockVal: V = E * [((APC / RR) * RI) + D] / RR, where D = APC * payout (grossed up for franking), RI = APC - D.

    APC <= 0 is floored to 0: the (APC / RR) * RI term would square a negative sign and turn losses into value."""
    if apc <= 0:
        return 0.0
    d = apc * payout
    ri = apc - d
    return div(equity_ps * (div(apc, rr) * ri + d * gross_up), rr)


def implied_return(e, apc, payout, price, gross_up):
    """RR that makes StockVal equal to price (the "implied return" practitioners compare with their hurdle)."""
    if e <= 0 or apc <= 0:
        return None, "undefined: equity or APC not positive"

    def f(rr):
        return stock_val(e, apc, rr, payout, gross_up) - price

    if f(0.005) < 0:
        return None, "below 0.5%: price exceeds value at any sensible required return"
    if f(1.0) > 0:
        return None, "above 100%"
    return bisect(f, 0.005, 1.0), None


def dcf(fcf_ps, g0, rr, terminal=0.025):
    """Owner-earnings DCF: FCF/share (after share-based pay) grows at g0, fading linearly to terminal growth over 10 years, discounted at rr."""
    if fcf_ps <= 0 or rr <= terminal + 0.005:
        return None
    pv, cf = 0.0, fcf_ps
    for t in range(1, 11):
        g = g0 + (terminal - g0) * (t - 1) / 9.0
        cf *= 1 + g
        pv += cf / pow_(1 + rr, t)
    tv = cf * (1 + terminal) / (rr - terminal)
    return pv + tv / pow_(1 + rr, 10)


# --- forensics

Piotroski = namedtuple("Piotroski", "score tested signals")


def _ratio(a, b):
    return a / b if a is not None and b is not None and b != 0 else None


def _gt(a, b):
    return a > b if a is not None and b is not None else None


def piotroski(f):
    """Piotroski (2000) F-score: nine binary signals on profitability, leverage/liquidity and efficiency. Scaled to /9
    when at least 6 signals can be tested."""
    sig = {k: None for k in ("roaPositive", "cfoPositive", "roaImproving", "accruals", "leverageFalling",
                             "currentRatioRising", "noDilution", "grossMarginRising", "assetTurnoverRising")}
    if len(f.years) < 2:
        return Piotroski(None, 0, sig)
    t, p = f.years[-1], f.years[-2]

    # Piotroski scales by beginning-of-year assets; t-2 assets are used for the prior year when available.
    pp = f.years[-3] if len(f.years) >= 3 else None
    p_begin_assets = coalesce(pp[K.TOTAL_ASSETS] if pp is not None else None, p[K.TOTAL_ASSETS])
    roa_t = _ratio(t[K.NET_INCOME], p[K.TOTAL_ASSETS])
    roa_p = _ratio(p[K.NET_INCOME], p_begin_assets)
    sig["roaPositive"] = roa_t > 0 if roa_t is not None else None
    sig["cfoPositive"] = t[K.CFO] > 0 if t[K.CFO] is not None else None
    sig["roaImproving"] = _gt(roa_t, roa_p)
    sig["accruals"] = _gt(t[K.CFO], t[K.NET_INCOME])
    lev_key = K.LONG_TERM_DEBT if t[K.LONG_TERM_DEBT] is not None and p[K.LONG_TERM_DEBT] is not None else K.TOTAL_DEBT  # same field both years
    lev_t, lev_p = _ratio(t[lev_key], t[K.TOTAL_ASSETS]), _ratio(p[lev_key], p[K.TOTAL_ASSETS])
    sig["leverageFalling"] = lev_t <= lev_p if lev_t is not None and lev_p is not None else None
    sig["currentRatioRising"] = _gt(_ratio(t[K.CURRENT_ASSETS], t[K.CURRENT_LIABILITIES]), _ratio(p[K.CURRENT_ASSETS], p[K.CURRENT_LIABILITIES]))
    st, sp = t[K.SHARES_DILUTED], p[K.SHARES_DILUTED]
    sig["noDilution"] = st <= sp * 1.005 if st is not None and sp is not None else None
    sig["grossMarginRising"] = _gt(_ratio(t[K.GROSS_PROFIT], t[K.REVENUE]), _ratio(p[K.GROSS_PROFIT], p[K.REVENUE]))
    sig["assetTurnoverRising"] = _gt(_ratio(t[K.REVENUE], p[K.TOTAL_ASSETS]), _ratio(p[K.REVENUE], p_begin_assets))

    tested = sum(1 for v in sig.values() if v is not None)
    if tested < 6:
        return Piotroski(None, tested, sig)
    passed = sum(1 for v in sig.values() if v is True)
    return Piotroski(int(cs_round(passed * 9.0 / tested)), tested, sig)


def altman_z(f, price):
    """Original (1968) public-manufacturer Altman Z = 1.2 WC/TA + 1.4 RE/TA + 3.3 EBIT/TA + 0.6 MVE/TL + 1.0 Sales/TA.
    Not meaningful for banks/insurers. Returns (z, zone, note)."""
    if f.is_financial:
        return None, "n/a", "Altman Z not applied to financial companies"
    if not f.years:
        return None, "n/a", "no data"
    y = f.years[-1]
    shares = shares_for_valuation(f)
    if (not is_pos(y[K.TOTAL_ASSETS]) or y[K.CURRENT_ASSETS] is None or y[K.CURRENT_LIABILITIES] is None
            or y[K.RETAINED_EARNINGS] is None or y[K.OPERATING_INCOME] is None or not is_pos(y[K.TOTAL_LIABILITIES])
            or y[K.REVENUE] is None or shares is None):
        return None, "n/a", "insufficient balance-sheet data for Altman Z"
    ta = y[K.TOTAL_ASSETS]
    z = (1.2 * (y[K.CURRENT_ASSETS] - y[K.CURRENT_LIABILITIES]) / ta
         + 1.4 * y[K.RETAINED_EARNINGS] / ta
         + 3.3 * y[K.OPERATING_INCOME] / ta
         + 0.6 * price * shares / y[K.TOTAL_LIABILITIES]
         + 1.0 * y[K.REVENUE] / ta)
    return z, "safe" if z > 2.99 else "grey" if z >= 1.81 else "distress", None


def beneish_m(f):
    """Beneish (1999) eight-variable M-score from year-over-year indices (receivables, margins, asset quality, growth,
    depreciation, SG&A, leverage, accruals). Returns (m, parts, note)."""
    parts = {}
    if len(f.years) < 2:
        return None, parts, "needs two years"
    t, p = f.years[-1], f.years[-2]

    def aq(y):  # asset quality: share of assets that are neither current nor PP&E
        if is_pos(y[K.TOTAL_ASSETS]) and y[K.CURRENT_ASSETS] is not None and y[K.PPE] is not None:
            return 1 - (y[K.CURRENT_ASSETS] + y[K.PPE]) / y[K.TOTAL_ASSETS]
        return None

    def dep(y):  # depreciation rate
        d, ppe = y[K.DEPRECIATION], y[K.PPE]
        return d / (d + ppe) if d is not None and ppe is not None and d + ppe != 0 else None

    def lv(y):
        if is_pos(y[K.TOTAL_ASSETS]) and y[K.CURRENT_LIABILITIES] is not None:
            return (y[K.CURRENT_LIABILITIES] + (y[K.LONG_TERM_DEBT] or 0)) / y[K.TOTAL_ASSETS]
        return None

    parts["DSRI"] = _ratio(_ratio(t[K.RECEIVABLES], t[K.REVENUE]), _ratio(p[K.RECEIVABLES], p[K.REVENUE]))
    parts["GMI"] = _ratio(_ratio(p[K.GROSS_PROFIT], p[K.REVENUE]), _ratio(t[K.GROSS_PROFIT], t[K.REVENUE]))
    parts["AQI"] = _ratio(aq(t), aq(p))
    parts["SGI"] = _ratio(t[K.REVENUE], p[K.REVENUE])
    parts["DEPI"] = _ratio(dep(p), dep(t))
    parts["SGAI"] = _ratio(_ratio(t[K.SGA], t[K.REVENUE]), _ratio(p[K.SGA], p[K.REVENUE]))
    parts["LVGI"] = _ratio(lv(t), lv(p))
    ni, cfo = t[K.NET_INCOME], t[K.CFO]
    parts["TATA"] = (ni - cfo) / t[K.TOTAL_ASSETS] if ni is not None and cfo is not None and is_pos(t[K.TOTAL_ASSETS]) else None

    # Neutral value (1.0, or 0 for TATA) substitutes for a missing index, but at most two may be missing.
    missing = [k for k, v in parts.items() if v is None]
    if len(missing) > 2:
        return None, parts, "too many missing inputs: %s" % ",".join(missing)

    def g(k, neutral):
        return coalesce(parts[k], neutral)

    m = (-4.84 + 0.920 * g("DSRI", 1) + 0.528 * g("GMI", 1) + 0.404 * g("AQI", 1) + 0.892 * g("SGI", 1)
         + 0.115 * g("DEPI", 1) - 0.172 * g("SGAI", 1) + 4.679 * g("TATA", 0) - 0.327 * g("LVGI", 1))
    return m, parts, "neutral values substituted for: %s" % ",".join(missing) if missing else None


# --- prices


def read_bars(*docs):
    """Bars per symbol (case-insensitive) as ascending (date, close) lists. Accepts: [1,2,3] | [{"t":..,"c":..}] |
    {"bars":{"SYM":[...]}} | {"symbol":"SYM","bars":[...]} | {"data":{...}} | {"SYM":[...]} | [doc, doc]."""
    res = CIDict()

    def add_series(sym, arr):
        if sym not in res:
            res[sym] = []
        lst = res[sym]
        for i, b in enumerate(arr, 1):
            c = j_num(coalesce(jget(b, "c"), jget(b, "close"))) if isinstance(b, dict) else None
            if c is not None:
                ts = j_str(coalesce(b.get("t"), b.get("timestamp")))
                d = None if ts is None else try_parse_date(ts, utc=True)
                t = d if d is not None else MIN_DATE + _dt.timedelta(days=i)
                lst.append((t.replace(hour=0, minute=0, second=0, microsecond=0), c))
            elif j_num(b) is not None:
                lst.append((MIN_DATE + _dt.timedelta(days=i), j_num(b)))

    def walk(n):
        n = unwrap(n)
        if isinstance(n, list):
            # A bare array of bars (or closes) is one unnamed series; otherwise it is a list of documents.
            first = n[0] if n else None
            if n and ((isinstance(first, dict) and coalesce(first.get("c"), first.get("close")) is not None) or j_num(first) is not None):
                add_series("_", n)
            else:
                for d in n:
                    walk(d)
            return
        if not isinstance(n, dict):
            return
        bars = n.get("bars")
        if isinstance(bars, dict):
            for k, v in bars.items():
                if isinstance(v, list):
                    add_series(k, v)
            return
        if isinstance(bars, list):  # single-symbol endpoint
            sym = j_str(n.get("symbol"))
            add_series("_" if sym is None else sym, bars)
            return
        for k, v in n.items():
            if isinstance(v, list):
                add_series(k, v)

    for d in docs:
        walk(d)
    for k in res.keys():
        last_by_date = {}
        for t, c in res[k]:
            last_by_date[t] = c
        res[k] = sorted(last_by_date.items(), key=lambda x: x[0])
    return res


def price_series(n, symbol=None):
    """Closes plus bars-per-year inferred from timestamp spacing (52 when there are no timestamps); (closes, ppy, problem)."""
    if isinstance(n, list) and all(j_num(x) is not None for x in n):
        return [j_num(x) for x in n], 52.0, None
    bars = read_bars(n)
    if len(bars) == 0:
        return [], 52.0, None if n is None else "price history supplied but no bars could be read"
    if symbol is not None and symbol in bars:
        s = bars[symbol]
    elif len(bars) == 1:
        s = bars.items()[0][1]
    else:
        return [], 52.0, "price history holds %d symbols (%s) and none is %s - ignored" % (len(bars), ",".join(bars.keys()[:5]), "" if symbol is None else symbol)
    gaps = [total_days(b[0] - a[0]) for a, b in zip(s, s[1:])]
    gaps = [d for d in gaps if d > 0 and s[0][0].year > 1900]
    ppy = cs_round(365.25 / median(gaps)) if gaps else 52.0
    return [c for _, c in s], 252.0 if ppy >= 200 else ppy, None


def max_drawdown(closes):
    if len(closes) < 2:
        return None
    peak, mdd = closes[0], 0.0
    for c in closes:
        peak = cmax(peak, c)
        mdd = cmax(mdd, 1 - div(c, peak))
    return mdd


def annual_vol(closes, periods_per_year=52.0):
    if len(closes) < 10:
        return None
    r = [math.log(closes[i] / closes[i - 1]) for i in range(1, len(closes)) if closes[i - 1] > 0 and closes[i] > 0]
    return stdev(r) * math.sqrt(periods_per_year)


def latest_prices(n):
    """Latest price per symbol from an Alpaca snapshot / latest-trade response or a plain {"SYM": price} map."""
    res = CIDict()

    def walk(node):
        node = unwrap(node)
        if isinstance(node, list):
            for x in node:
                walk(x)
            return
        if not isinstance(node, dict):
            return
        if isinstance(node.get("snapshots"), dict):
            walk(node["snapshots"])
            return
        if isinstance(node.get("trades"), dict):
            walk(node["trades"])
            return
        for k, v in node.items():
            p = j_num(v)
            if p is not None:
                res[k] = p
                continue
            if isinstance(v, dict):
                price = coalesce(j_num(jget(v.get("latestTrade"), "p")), j_num(v.get("p")),
                                 j_num(jget(v.get("dailyBar"), "c")), j_num(jget(v.get("prevDailyBar"), "c")))
                if price is not None:
                    res[k] = price

    walk(n)
    return res


# =============================================================================================
# edgar: SEC companyfacts -> fundamentals.json
# =============================================================================================

# Ordered tag fallbacks. The first tag with a value for a given fiscal year wins (tags change across years).
EDGAR_FLOW = {
    K.REVENUE: ["Revenues", "RevenueFromContractWithCustomerExcludingAssessedTax", "RevenueFromContractWithCustomerIncludingAssessedTax", "SalesRevenueNet", "SalesRevenueGoodsNet"],
    "costOfRevenue": ["CostOfRevenue", "CostOfGoodsAndServicesSold", "CostOfGoodsSold"],
    "pretaxIncome": ["IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest", "IncomeLossFromContinuingOperationsBeforeIncomeTaxesMinorityInterestAndIncomeLossFromEquityMethodInvestments"],
    K.GROSS_PROFIT: ["GrossProfit"],
    K.OPERATING_INCOME: ["OperatingIncomeLoss"],
    K.NET_INCOME: ["NetIncomeLoss", "NetIncomeLossAvailableToCommonStockholdersBasic", "ProfitLoss"],
    K.DIVIDENDS_PAID: ["PaymentsOfDividends", "PaymentsOfDividendsCommonStock", "PaymentsOfOrdinaryDividends"],
    K.BUYBACKS: ["PaymentsForRepurchaseOfCommonStock"],
    K.SHARE_ISSUANCE: ["ProceedsFromIssuanceOfCommonStock", "ProceedsFromStockOptionsExercised"],
    K.INTEREST_EXPENSE: ["InterestExpense", "InterestExpenseNonoperating", "InterestExpenseDebt"],
    K.CFO: ["NetCashProvidedByUsedInOperatingActivities", "NetCashProvidedByUsedInOperatingActivitiesContinuingOperations"],
    K.CAPEX: ["PaymentsToAcquirePropertyPlantAndEquipment", "PaymentsToAcquireProductiveAssets"],
    K.SHARE_BASED_COMP: ["ShareBasedCompensation", "AllocatedShareBasedCompensationExpense"],
    K.DEPRECIATION: ["DepreciationDepletionAndAmortization", "DepreciationAndAmortization", "DepreciationAmortizationAndAccretionNet", "Depreciation"],
    K.SGA: ["SellingGeneralAndAdministrativeExpense"],
    K.SHARES_DILUTED: ["WeightedAverageNumberOfDilutedSharesOutstanding", "WeightedAverageNumberOfSharesOutstandingBasic"],
}

EDGAR_INSTANT = {
    K.TOTAL_ASSETS: ["Assets"],
    K.CURRENT_ASSETS: ["AssetsCurrent"],
    K.CURRENT_LIABILITIES: ["LiabilitiesCurrent"],
    K.TOTAL_LIABILITIES: ["Liabilities"],
    K.EQUITY: ["StockholdersEquity", "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest"],
    "equityInclNci": ["StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest", "StockholdersEquity"],
    K.RETAINED_EARNINGS: ["RetainedEarningsAccumulatedDeficit"],
    K.CASH: ["CashAndCashEquivalentsAtCarryingValue", "CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents", "Cash"],
    K.RECEIVABLES: ["AccountsReceivableNetCurrent", "ReceivablesNetCurrent"],
    K.PPE: ["PropertyPlantAndEquipmentNet", "PropertyPlantAndEquipmentAndFinanceLeaseRightOfUseAssetAfterAccumulatedDepreciationAndAmortization"],
    "ltdNoncurrent": ["LongTermDebtNoncurrent", "LongTermDebtAndCapitalLeaseObligations"],
    "ltdTotal": ["LongTermDebt", "DebtInstrumentCarryingAmount"],
    "ltdCurrent": ["LongTermDebtCurrent"],
    "debtCurrent": ["DebtCurrent"],  # by definition already includes short-term borrowings / commercial paper
    "shortTerm": ["ShortTermBorrowings", "CommercialPaper"],
}

Fact = namedtuple("Fact", "start end val form filed accn")


COVER_MIN_RATIO, COVER_MAX_RATIO = 0.8, 1.25  # cover count / diluted shares: outside this the two disagree


def pick_share_count(cover, diluted, floor):
    """Which share count to value on: the cover-page count, or diluted weighted-average shares when the cover count is
    missing, out of date or far below them. Companies with several share classes report the cover count per class, and
    companyfacts leaves out per-class values, so what is left can be years old or one class only.

    cover is (value, as-of date) or None; diluted a fact with start, end, val, form and filed, or None; floor the oldest
    date either may have (the latest fiscal year end). Returns ("cover" | "diluted" | None, note or None)."""
    def old(end):
        return floor is not None and total_days(floor - end) > 10

    had = "" if cover is None else "%s as of %s" % (f_num(cover[0]), ymd(cover[1]))
    if cover is not None and (old(cover[1]) or not cover[0] > 0):
        cover = None
    if diluted is not None and old(diluted.end):
        diluted = None
    if diluted is None:
        if cover is not None:
            return "cover", None
        return None, (SHARES_NOTE + "no current share count in SEC companyfacts (%s) - left empty, and nothing per share can be computed. Take the "
                      "count from the latest filing and record it as a sharesDiluted amendment for the latest fiscal year."
                      % ("the last cover-page count is " + had if had else "no cover-page count, no diluted shares"))
    used = "%s for %s to %s (%s filed %s)" % (f_num(diluted.val), ymd(diluted.start), ymd(diluted.end), diluted.form, ymd(diluted.filed))
    if cover is None or total_days(diluted.end - cover[1]) > 10:
        return "diluted", (SHARES_NOTE + ("the last cover-page count (%s) is older than the latest reported period" % had if had
                                          else "there is no cover-page count for the company as a whole")
                           + ", so diluted weighted-average shares are used instead: %s. Companies with several share classes report cover "
                             "counts per class, which SEC companyfacts leaves out." % used)
    ratio = cover[0] / diluted.val
    if ratio < COVER_MIN_RATIO:
        return "diluted", (SHARES_NOTE + "the cover-page count (%s) is only %s of diluted weighted-average shares, so it probably covers one share "
                           "class: the diluted figure is used instead: %s. After a reverse split or a large buyback the cover count is the right one - "
                           "check the filing." % (had, f_pct(ratio, 0), used))
    if ratio > COVER_MAX_RATIO:
        return "cover", (SHARES_NOTE + "the cover-page count (%s) is %s times diluted weighted-average shares (%s) and is kept: a split, share issue "
                         "or conversion since then explains that, but check the filing." % (had, f_fixed(ratio, 1), used))
    return "cover", None


def latest_diluted(by_tag):
    """The newest weighted-average share count: latest period end, then the earlier tag (diluted before basic), then the
    shortest period (a quarter is more current than nine months), then the latest filing. by_tag: facts per tag, in order."""
    xs = [(i, f) for i, facts in enumerate(by_tag) for f in facts if f.start is not None and f.val > 0]
    if not xs:
        return None
    return min(xs, key=lambda x: (-x[1].end.toordinal(), x[0], total_days(x[1].end - x[1].start), -x[1].filed.toordinal()))[1]


def cmd_edgar(a):
    tickers = kit_tickers(a, "edgar")
    ua = sec_user_agent(a)[0]
    if ua is None:
        raise UsageError("SEC requires a descriptive User-Agent with contact details: pass --user-agent \"Your Name your@email\", "
                         "set SEC_USER_AGENT, or run `valuekit config --sec-user-agent \"Your Name your@email\"` once")
    years = a.integer("years", 10)
    out_dir = a.text("out-dir")
    # With --out-dir, a manual file there is kept (as by fetch) unless --replace-manual.
    kept = [] if out_dir is None or a.text("replace-manual") == "true" else \
        [t for t in tickers if _is_manual(os.path.join(out_dir, "%s.fundamentals.json" % t))]
    todo = [t for t in tickers if t not in kept]
    fetched = edgar_fetch_many(todo, ua, years, out_dir) if todo else []
    if kept:
        out_write([kept_manual(t, os.path.join(out_dir, "%s.fundamentals.json" % t)) if t in kept
                   else next(r for r in fetched if node_str(r["ticker"]) == t) for t in tickers])
    else:
        out_write(fetched[0] if len(fetched) == 1 and out_dir is None else fetched)


def edgar_fetch_many(tickers, ua, years, out_dir):
    """Fetches each ticker from SEC EDGAR. With out_dir, writes files and returns per-ticker summaries; otherwise returns the fundamentals."""
    headers = {"User-Agent": ua, "Accept": "application/json"}
    cik_by_ticker = _sec_cik_map(headers)

    results = []
    for ticker in tickers:
        ct = cik_by_ticker.get(ticker.replace(".", "-"))
        if ct is None:
            results.append({"ticker": ticker, "status": "error", "reason": EDGAR_NOT_FOUND})
            continue
        try:
            f = _edgar_build(headers, ticker, ct[0], ct[1], years)
            doc = f.to_json()
            if out_dir is not None:
                create_directory(out_dir)
                path = os.path.join(out_dir, "%s.fundamentals.json" % ticker)
                write_all_text(path, file_json(doc))
                results.append({"ticker": ticker, "status": "ok", "source": "edgar", "file": path, "fetchedAt": f.fetched_at, "years": len(f.years), "notes": list(f.notes)})
            else:
                results.append(doc)
        except UsageError:
            raise
        except Exception as ex:  # noqa: BLE001 - mirrors `catch (Exception ex) when (ex is not UsageException)`
            results.append({"ticker": ticker, "status": "error", "reason": message_of(ex)})
    return results


EDGAR_NOT_FOUND = "ticker not found in SEC company_tickers.json (foreign filer, ETF or delisted?)"


def _sec_cik_map(headers):
    """SEC's ticker map (dots written as dashes): ticker -> (10-digit CIK, company title)."""
    ticker_map = _sec_get_json(headers, "%s/files/company_tickers.json" % sec_www(), 7 * 86400)[0]
    if not isinstance(ticker_map, dict):
        raise DotNetError("InvalidOperationException", "The node must be of type 'JsonObject'.")
    cik_by_ticker = CIDict()
    for v in ticker_map.values():
        if v is None or jget(v, "ticker") is None or jget(v, "title") is None or j_num(jget(v, "cik_str")) is None:
            raise null_ref()
        cik = int(j_num(v["cik_str"]))
        cik_by_ticker[node_str(v["ticker"]).replace(".", "-")] = (("-" if cik < 0 else "") + str(abs(cik)).zfill(10), node_str(v["title"]))
    return cik_by_ticker


def _edgar_build(headers, ticker, cik, title, years):
    facts, facts_at = _sec_get_json(headers, "%s/api/xbrl/companyfacts/CIK%s.json" % (sec_data(), cik), 12 * 3600)
    subs = _sec_get_json(headers, "%s/submissions/CIK%s.json" % (sec_data(), cik), 12 * 3600)[0]
    gaap = jget(jget(facts, "facts"), "us-gaap")
    if not isinstance(gaap, dict):
        raise DotNetError("InvalidOperationException", "no us-gaap facts (IFRS/foreign filer?) - use the web-research fallback")

    cache = {}

    def series(tag, unit="USD"):
        if (tag, unit) in cache:
            return cache[(tag, unit)]
        arr = jget(jget(gaap.get(tag), "units"), unit)
        lst = []
        for x in arr if isinstance(arr, list) else []:
            if x is None:
                continue
            form = node_str(jget(x, "form")) or ""
            if not form.startswith(("10-K", "10-Q", "8-K")):
                continue
            start = parse_date(node_str(x["start"])) if x.get("start") is not None else None
            val = j_num(x.get("val"))
            if val is None:
                continue
            if x.get("end") is None or x.get("filed") is None:
                raise null_ref()
            lst.append(Fact(start, parse_date(node_str(x["end"])), val, form, parse_date(node_str(x["filed"])), node_str(x.get("accn"))))
        cache[(tag, unit)] = lst
        return lst

    def annual(fact):
        return fact.start is not None and 330 <= total_days(fact.end - fact.start) <= 400

    # Fiscal year ends = period ends of annual net income reported on 10-K forms.
    ends = sorted({fact.end for t in EDGAR_FLOW[K.NET_INCOME] for fact in series(t) if annual(fact) and fact.form.startswith("10-K")})
    # Ends less than ~300 days after the previous fiscal-year end belong to that year (52/53-week years drift by days; FY changes give short years).
    fy_ends = []
    for e in ends:
        if not fy_ends or total_days(e - fy_ends[-1]) > 300:
            fy_ends.append(e)
        else:
            fy_ends[-1] = e
    prior_end = fy_ends[-2] if len(fy_ends) > 1 else None  # the fiscal year before the latest one
    fy_ends = take_last(fy_ends, years)
    if not fy_ends:
        raise DotNetError("InvalidOperationException", "no annual 10-K net income facts found")

    fallbacks = {}  # "key<-Tag" -> fiscal year labels
    label_of = {}  # fiscal year end -> its label, so notes name the year as "fy" does

    def note(what, end):
        fallbacks.setdefault(what, set()).add(label_of[end])

    def pick(tags, end, flow, unit="USD", key=None):
        for i, tag in enumerate(tags):
            match = None
            for fact in series(tag, unit):
                if abs(total_days(fact.end - end)) <= 10 and (not flow or annual(fact)):
                    if match is None or fact.filed > match.filed:  # latest filing wins, first on ties
                        match = fact
            if match is None:
                continue
            if i > 0 and key is not None:
                note("%s<-%s" % (key, tag), end)
            return match.val
        return None

    fund = Fundamentals()
    fund.ticker, fund.name, fund.cik, fund.source = ticker, title, cik, "SEC EDGAR companyfacts CIK%s" % cik
    fund.fetched_at = facts_at.strftime("%Y-%m-%dT%H:%M:%SZ")  # when SEC served the data (cache write time if cached)
    fund.sic = j_int(jget(subs, "sic"))
    fund.sic_description = node_str(jget(subs, "sicDescription"))
    fund.is_financial = fund.sic is not None and 6000 <= fund.sic < 6800

    def first_10k_accn(end):
        """The accession of the earliest-filed 10-K reporting annual net income for this year end: an IPO's first 10-K
        carries every comparative year, so its years share one accession (the seasoning rule counts distinct ones)."""
        match = None
        for t in EDGAR_FLOW[K.NET_INCOME]:
            for fact in series(t):
                if fact.form.startswith("10-K") and annual(fact) and abs(total_days(fact.end - end)) <= 10:
                    if match is None or fact.filed < match.filed:  # earliest filing wins, first on ties
                        match = fact
        return match.accn if match is not None else None

    for end in fy_ends:
        label = str(end.year - 1 if end.month == 1 and end.day <= 7 else end.year)
        if any(x.fy == label for x in fund.years):
            label = "%04d-%02d" % (end.year, end.month)
        label_of[end] = label
        y = Year(label, end)
        y.accn = first_10k_accn(end)
        for k, tags in EDGAR_FLOW.items():
            if k not in ("costOfRevenue", "pretaxIncome"):
                y[k] = pick(tags, end, True, "shares" if k == K.SHARES_DILUTED else "USD", key=k)
        for k, tags in EDGAR_INSTANT.items():
            if k not in ("ltdNoncurrent", "ltdTotal", "ltdCurrent", "debtCurrent", "shortTerm", "equityInclNci"):
                y[k] = pick(tags, end, False, key=k)
        had_gp, had_oi, had_tl = y[K.GROSS_PROFIT] is not None, y[K.OPERATING_INCOME] is not None, y[K.TOTAL_LIABILITIES] is not None
        if y[K.GROSS_PROFIT] is None and y[K.REVENUE] is not None:
            cost = pick(EDGAR_FLOW["costOfRevenue"], end, True)
            y[K.GROSS_PROFIT] = y[K.REVENUE] - cost if cost is not None else None
        if y[K.OPERATING_INCOME] is None:
            # EBIT proxy when no operating-income line is tagged: pre-tax income + interest expense.
            pti = pick(EDGAR_FLOW["pretaxIncome"], end, True)
            y[K.OPERATING_INCOME] = pti + (y[K.INTEREST_EXPENSE] or 0) if pti is not None else None
        if y[K.TOTAL_LIABILITIES] is None and y[K.TOTAL_ASSETS] is not None:
            eq_all = pick(EDGAR_INSTANT["equityInclNci"], end, False)
            if eq_all is not None:
                y[K.TOTAL_LIABILITIES] = y[K.TOTAL_ASSETS] - eq_all
        if not had_gp and y[K.GROSS_PROFIT] is not None:
            note("grossProfit<-revenue minus cost of revenue", end)
        if not had_oi and y[K.OPERATING_INCOME] is not None:
            note("operatingIncome<-pre-tax income plus interest (EBIT proxy)", end)
        if not had_tl and y[K.TOTAL_LIABILITIES] is not None:
            note("totalLiabilities<-assets minus total equity", end)
        ltd_nc = pick(EDGAR_INSTANT["ltdNoncurrent"], end, False)
        ltd_cur = pick(EDGAR_INSTANT["ltdCurrent"], end, False)
        st = pick(EDGAR_INSTANT["shortTerm"], end, False)
        if ltd_cur is None:
            dc = pick(EDGAR_INSTANT["debtCurrent"], end, False)
            if dc is not None:
                ltd_cur, st = dc, None  # DebtCurrent already includes short-term debt
        ltd_tot = pick(EDGAR_INSTANT["ltdTotal"], end, False)
        y[K.LONG_TERM_DEBT] = coalesce(ltd_nc, ltd_tot)
        if ltd_nc is not None:
            y[K.TOTAL_DEBT] = ltd_nc + (ltd_cur or 0) + (st or 0)
        elif ltd_tot is not None:
            y[K.TOTAL_DEBT] = ltd_tot + (st or 0)
        elif ltd_cur is not None:
            y[K.TOTAL_DEBT] = ltd_cur + (st or 0)
        else:
            y[K.TOTAL_DEBT] = st
        y[K.UNUSUAL_ITEMS] = None
        fund.years.append(y)

    def year_to_date(tag, after, end=None):
        """The longest period of `tag` that starts right after fiscal year end `after` and is shorter than a year,
        optionally ending on a given date."""
        match = None
        for fact in series(tag):
            if (fact.start is None or abs(total_days(fact.start - after) - 1) > 10 or annual(fact)
                    or (end is not None and abs(total_days(fact.end - end)) > 10)):
                continue
            if match is None or (fact.end, fact.filed) > (match.end, match.filed):
                match = fact
        return match

    def interim():
        """The cash-flow lines of the newest 10-Q after the latest fiscal year, with the same months a year earlier.
        Each line uses the tag its fiscal-year figure came from, so the three parts are comparable."""
        last_end = fy_ends[-1]
        if prior_end is None or not 330 <= total_days(last_end - prior_end) <= 400:
            return None  # a changed fiscal year: the months do not line up
        it = None
        for k in K.INTERIM:
            tag = next((t for t in EDGAR_FLOW[k] if any(annual(x) and abs(total_days(x.end - last_end)) <= 10 for x in series(t))), None)
            cur = None if tag is None else year_to_date(tag, last_end, None if it is None else it.end)
            if it is None:
                if cur is None:  # operating cash flow comes first: without it there is no interim
                    return None
                it = Interim(cur.start, cur.end)
            pri = None if cur is None else year_to_date(tag, prior_end, _add_years(cur.end, -1))
            it.current[k], it.prior[k] = None if cur is None else cur.val, None if pri is None else pri.val
        return it

    fund.interim = interim()

    # Shares outstanding from the cover page (dei), checked against diluted shares. Several classes on the same filing are summed.
    cover = None
    so = jget(jget(jget(jget(jget(facts, "facts"), "dei"), "EntityCommonStockSharesOutstanding"), "units"), "shares")
    if isinstance(so, list) and so:
        by_accn = {}
        for x in so:
            if x is not None:
                if jget(x, "accn") is None or jget(x, "filed") is None or jget(x, "end") is None:
                    raise null_ref()
                by_accn.setdefault(node_str(x["accn"]), []).append(x)
        if not by_accn:
            raise DotNetError("InvalidOperationException", "Sequence contains no elements")
        latest = None  # (filed, sum): the most recently filed accession, summing the classes at its latest period end
        for group in by_accn.values():
            filed = max(node_str(x["filed"]) for x in group)
            top_end = max(node_str(x["end"]) for x in group)
            s = total(coalesce(j_num(x.get("val")), 0) for x in group if node_str(x["end"]) == top_end)
            if latest is None or filed > latest[0]:
                latest = (filed, s, parse_date(top_end))
        cover = (latest[1], latest[2])
    diluted = latest_diluted([series(t, "shares") for t in EDGAR_FLOW[K.SHARES_DILUTED]])
    choice, shares_note = pick_share_count(cover, diluted, fy_ends[-1])
    fund.shares_outstanding = cover[0] if choice == "cover" else diluted.val if choice == "diluted" else None
    if shares_note is not None:
        fund.notes.append(shares_note)

    for what in sorted(fallbacks):
        fund.notes.append("fallback XBRL concept used: %s (FY%s) - check comparability, e.g. basic vs diluted shares or equity incl. non-controlling interest"
                          % (what, ", FY".join(sorted(fallbacks[what]))))
    fund.notes.append("unusualItems is not available from XBRL: review the 10-K (or news) and set after-tax unusual gains (+) / losses (-) per year before trusting NROE.")
    fund.notes.append("totalDebt excludes operating-lease liabilities.")
    if fund.is_financial:
        fund.notes.append("SIC %s is a financial company: Altman Z, gross margin and debt/FCF tests are not meaningful." % fund.sic)
    missing = [k for k in K.CORE if any(y[k] is None for y in take_last(fund.years, 5))]
    if missing:
        fund.notes.append("missing in at least one of the last 5 years: %s - fill from the filing or a secondary source if material." % ", ".join(missing))
    return fund


def _sec_get_json(headers, url, max_age_seconds):
    """GET with an on-disk cache (SHA1 of the URL) and SEC-friendly throttling; returns (node, fetchedAt UTC)."""
    cache_dir = os.environ.get("VALUEKIT_CACHE_DIR") or os.path.join(os.path.expanduser("~"), ".cache", "valuekit", "edgar")
    create_directory(cache_dir)
    cache = os.path.join(cache_dir, hashlib.sha1(url.encode("utf-8")).hexdigest().upper() + ".json")
    if os.path.isfile(cache):
        written = _dt.datetime.fromtimestamp(os.path.getmtime(cache), _dt.timezone.utc).replace(tzinfo=None)
        if (_utcnow() - written).total_seconds() < max_age_seconds:
            try:
                return parse_json(read_all_text(cache)), written
            except DotNetError as ex:
                if ex.type_name != "JsonReaderException":
                    raise
                try:
                    os.remove(cache)  # corrupt cache entry: refetch
                except FileNotFoundError:
                    pass  # another run removed it first
    attempt = 0
    while True:
        time.sleep(0.12)  # stay well under SEC's 10 requests/second
        status, body = http_get(url, headers, 100)
        if (status == 429 or status >= 500) and attempt < 3:
            retry_delay(1.0 * (attempt + 1))
            attempt += 1
            continue
        if status == 403:
            raise DotNetError("HttpRequestException", "SEC returned 403: the User-Agent lacks real contact details, or SEC is throttling or blocking this network "
                              "(common for cloud and sandbox IPs) - retry later, or build a manual fundamentals file from the filings")
        if not 200 <= status < 300:
            raise DotNetError("HttpRequestException", "SEC returned HTTP %d for %s" % (status, url))
        text = body_text(body)
        node = parse_json(text)  # validate before caching
        # Write a private temp file, then swap it in: a concurrent reader never sees a half-written entry.
        tmp = "%s.%d.tmp" % (cache, os.getpid())
        write_all_text(tmp, text)
        try:
            os.replace(tmp, cache)
        except OSError as ex:
            raise _io_error(ex, cache) from None
        return node, _utcnow()


# =============================================================================================
# facts: descriptive dump of what a company has filed and reported. No valuation, no rating.
# =============================================================================================

FACTS_PURPOSE = "description only - not a valuation"
FACTS_FLOW_KEYS = [("revenue", K.REVENUE), ("netIncome", K.NET_INCOME), ("operatingCashFlow", K.CFO), ("capex", K.CAPEX)]
FACTS_KEY_FORMS = ["10-K", "10-Q", "S-1", "S-1/A", "424B4", "8-K"]
FACTS_DEBT_PARTS = ["ltdNoncurrent", "ltdTotal", "ltdCurrent", "debtCurrent", "shortTerm"]

# One reported value with its source. start is None for balance-sheet (instant) values; form/filed/tag are None when
# the value comes from a fundamentals file rather than from SEC companyfacts.
Reported = namedtuple("Reported", "tag idx start end val form filed accn")


def _days(f):
    return None if f.start is None else total_days(f.end - f.start)


class _Figures:
    def __init__(self):
        self.flows = {}  # name -> (annual, quarter, latest)
        self.cash = self.equity = self.debt = self.shares = None
        self.runway_capex = self.prior_annual_revenue = self.prior_quarter_revenue = None


def cmd_facts(a):
    if len(a.positional) != 1:
        raise UsageError("facts: exactly one ticker or fundamentals.json required")
    arg = a.positional[0]
    doc = _facts_from_file(arg) if os.path.isfile(arg) or lower_inv(arg).endswith(".json") else _facts_from_edgar(a)
    path = a.text("out")
    if path is not None:
        write_all_text(path, file_json(doc))
    out_write(doc)


def _better(f, best, longest):
    if f.end != best.end:
        return f.end > best.end
    if longest and _days(f) != _days(best):
        return _days(f) > _days(best)
    if f.idx != best.idx:
        return f.idx < best.idx  # the earlier tag in the fallback list wins
    return f.filed > best.filed  # then the latest filing (restatements)


def _best(xs, ok, longest=False):
    """The fact with the latest period end among those accepted; with `longest`, the longest period ending then."""
    best = None
    for f in xs:
        if ok(f) and (best is None or _better(f, best, longest)):
            best = f
    return best


def _is_annual(f):
    d = _days(f)
    return d is not None and 330 <= d <= 400


def _is_quarter(f):
    d = _days(f)
    return d is not None and 80 <= d <= 100


def _near(a, b):
    return abs(total_days(a - b)) <= 10


def _add_years(d, n):
    """DateTime.AddYears: Feb 29 becomes Feb 28 in a non-leap year."""
    try:
        return d.replace(year=d.year + n)
    except ValueError:
        return d.replace(year=d.year + n, day=28)


def _any(_):
    return True


def _facts_from_edgar(a):
    tickers = kit_tickers(a, "facts")
    if len(tickers) != 1:
        raise UsageError("facts: exactly one ticker or fundamentals.json required")
    ticker = tickers[0]
    ua = sec_user_agent(a)[0]
    if ua is None:
        raise UsageError("SEC requires a descriptive User-Agent with contact details: pass --user-agent \"Your Name your@email\", "
                         "set SEC_USER_AGENT, or run `valuekit config --sec-user-agent \"Your Name your@email\"` once")
    headers = {"User-Agent": ua, "Accept": "application/json"}
    ct = _sec_cik_map(headers).get(ticker.replace(".", "-"))
    if ct is None:
        raise DotNetError("InvalidOperationException", "%s: %s" % (ticker, EDGAR_NOT_FOUND))
    cik, title = ct
    facts, facts_at = _sec_get_json(headers, "%s/api/xbrl/companyfacts/CIK%s.json" % (sec_data(), cik), 12 * 3600)
    subs = _sec_get_json(headers, "%s/submissions/CIK%s.json" % (sec_data(), cik), 12 * 3600)[0]
    gaap = jget(jget(facts, "facts"), "us-gaap")
    if not isinstance(gaap, dict):
        raise DotNetError("InvalidOperationException", "no us-gaap facts (IFRS/foreign filer?) - use the web-research fallback")

    # Every form counts here (10-K, 10-Q, S-1, 424B4, ...): the point is what has been reported, and where.
    def read(concept, unit, tag, idx):
        lst = []
        arr = jget(jget(concept, "units"), unit)
        for x in arr if isinstance(arr, list) else []:
            if x is None:
                continue
            val = j_num(jget(x, "val"))
            if val is None:
                continue
            end_s, filed_s, start_s = node_str(jget(x, "end")), node_str(jget(x, "filed")), node_str(jget(x, "start"))
            end = None if end_s is None else try_parse_date(end_s, False)
            filed = None if filed_s is None else try_parse_date(filed_s, False)
            if end is None or filed is None:
                continue
            start = None if start_s is None else try_parse_date(start_s, False)
            lst.append(Reported(tag, idx, start, end, val, node_str(jget(x, "form")), filed, node_str(jget(x, "accn"))))
        return lst

    def all_facts(tags, flow, unit="USD"):
        return [f for i, t in enumerate(tags) for f in read(gaap.get(t), unit, t, i) if flow == (f.start is not None)]

    fig = _Figures()
    notes = []
    for name, key in FACTS_FLOW_KEYS:
        xs = all_facts(EDGAR_FLOW[key], True)
        fig.flows[name] = (_best(xs, _is_annual), _best(xs, _is_quarter), _best(xs, _any, longest=True))
        if name == "revenue":
            ra, rq = fig.flows[name][0], fig.flows[name][1]
            if ra is not None:
                fig.prior_annual_revenue = _best(xs, lambda f: _is_annual(f) and _near(f.end, _add_years(ra.end, -1)))
            if rq is not None:
                fig.prior_quarter_revenue = _best(xs, lambda f: _is_quarter(f) and _near(f.end, _add_years(rq.end, -1)))
        cf = fig.flows["operatingCashFlow"][2] if "operatingCashFlow" in fig.flows else None
        if name == "capex" and cf is not None:
            fig.runway_capex = _best(xs, lambda f: f.start == cf.start and f.end == cf.end)
    fig.cash = _best(all_facts(EDGAR_INSTANT[K.CASH], False), _any)
    fig.equity = _best(all_facts(EDGAR_INSTANT[K.EQUITY], False), _any)

    # Total debt on the latest date any debt concept is reported, combined as `edgar` combines it for a fiscal year.
    debt = {k: all_facts(EDGAR_INSTANT[k], False) for k in FACTS_DEBT_PARTS}
    latest_debt = _best([f for k in FACTS_DEBT_PARTS for f in debt[k]], _any)
    if latest_debt is not None:
        def at(k):
            return _best(debt[k], lambda f: f.end == latest_debt.end)

        nc, cur, st, tot = at("ltdNoncurrent"), at("ltdCurrent"), at("shortTerm"), at("ltdTotal")
        dc = at("debtCurrent")
        if cur is None and dc is not None:
            cur, st = dc, None  # DebtCurrent already includes short-term debt
        parts = [nc, cur, st] if nc is not None else [tot, st] if tot is not None else [cur, st] if cur is not None else [st]
        used = [f for f in parts if f is not None]
        first = used[0]
        fig.debt = Reported("derived: " + " + ".join(f.tag for f in used), 0, None, latest_debt.end, total(f.val for f in used), first.form, first.filed, first.accn)
        notes.append("totalDebt excludes operating-lease liabilities.")
    else:
        notes.append("totalDebt: no debt concept is tagged - unknown, not zero.")

    # Shares outstanding from the latest filing's cover page (dei), checked against diluted shares as `edgar` does; several
    # classes on the same filing are summed.
    cover = read(jget(jget(jget(facts, "facts"), "dei"), "EntityCommonStockSharesOutstanding"), "shares", "dei:EntityCommonStockSharesOutstanding", 0)
    latest_cover = None
    for f in cover:
        if latest_cover is None or f.filed > latest_cover.filed:
            latest_cover = f
    if latest_cover is not None:
        same_filing = [f for f in cover if f.accn == latest_cover.accn]
        end = max(f.end for f in same_filing)
        fig.shares = latest_cover._replace(end=end, val=total(f.val for f in same_filing if f.end == end))
    diluted = latest_diluted([read(gaap.get(t), "shares", t, i) for i, t in enumerate(EDGAR_FLOW[K.SHARES_DILUTED])])
    latest_year = fig.flows["netIncome"][0]
    choice, shares_note = pick_share_count(None if fig.shares is None else (fig.shares.val, fig.shares.end), diluted,
                                           None if latest_year is None else latest_year.end)
    if choice != "cover":
        fig.shares = diluted if choice == "diluted" else None
    if shares_note is not None:
        notes.append(shares_note)

    scope_reasons, scope_warning = [], None
    try:
        scope_reasons, scope_warning = method_scope(_edgar_build(headers, ticker, cik, title, 10))
    except DotNetError as ex:
        if ex.type_name != "InvalidOperationException":
            raise
        scope_reasons.append("track record: %s - no fiscal year has been reported in the company's own 10-K (%d required)" % (ex, SCOPE_MIN_YEARS))

    fye = node_str(jget(subs, "fiscalYearEnd"))
    head = {
        "purpose": FACTS_PURPOSE, "ticker": ticker, "name": title, "cik": cik, "sic": j_int(jget(subs, "sic")),
        "sicDescription": node_str(jget(subs, "sicDescription")),
        "fiscalYearEnd": "%s-%s" % (fye[:2], fye[2:]) if fye is not None and len(fye) == 4 else fye,
        "source": "SEC EDGAR companyfacts and submissions CIK%s" % cik, "fetchedAt": facts_at.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "units": "USD as filed (whole dollars, not millions); shares in units",
        "filings": _facts_filings(subs, notes),
    }
    notes.insert(0, "figures are as reported in the cited filing (form, accn, filed): nothing is normalised, adjusted or forecast.")
    notes.insert(1, "cash-flow lines in a 10-Q are year-to-date, so their `quarter` figure is usually the first fiscal quarter: read `latestPeriod` for the newest.")
    return _facts_render(head, fig, scope_reasons, scope_warning, notes)


def _facts_filings(subs, notes):
    rec = jget(jget(subs, "filings"), "recent")
    forms, dates = (jget(rec, "form"), jget(rec, "filingDate")) if isinstance(rec, dict) else (None, None)
    if not isinstance(forms, list) or not isinstance(dates, list):
        notes.append("the SEC submissions index lists no filings: filing history not available.")
        return None
    rows = [(node_str(x) or "", (node_str(dates[i]) or "") if i < len(dates) else "") for i, x in enumerate(forms)]
    files = jget(jget(subs, "filings"), "files")
    older = isinstance(files, list) and len(files) > 0
    if older:
        notes.append("older filings are paged outside the SEC's recent list and are not counted in `filings`.")

    def edge(form, last):
        ds = sorted(d for f, d in rows if f == form and d)
        return None if not ds else ds[-1] if last else ds[0]

    by_form = {}
    for f, _ in rows:
        by_form[f] = by_form.get(f, 0) + 1
    return {
        "listed": len(rows), "olderFilingsNotListed": older,
        "own10K": sum(1 for f, _ in rows if f.startswith("10-K") and not f.endswith("/A")),
        "forms": {k: {"count": sum(1 for f, _ in rows if f == k), "first": edge(k, False), "last": edge(k, True)} for k in FACTS_KEY_FORMS},
        "byForm": {k: by_form[k] for k in sorted(by_form)},
    }


def _facts_from_file(path):
    f = Fundamentals.load(path)
    fig = _Figures()
    dated = [y for y in f.years if y.end is not None]
    ly = dated[-1] if dated else None
    py = dated[-2] if len(dated) > 1 else None

    def of(y, k):
        return None if y is None or y[k] is None else Reported(None, 0, None, y.end, y[k], None, None, y.accn)

    for name, key in FACTS_FLOW_KEYS:
        fig.flows[name] = (of(ly, key), None, of(ly, key))
    fig.prior_annual_revenue = of(py, K.REVENUE)
    fig.runway_capex = of(ly, K.CAPEX)
    fig.cash, fig.equity, fig.debt = of(ly, K.CASH), of(ly, K.EQUITY), of(ly, K.TOTAL_DEBT)
    if f.shares_outstanding is not None and ly is not None:
        fig.shares = Reported(None, 0, None, ly.end, f.shares_outstanding, None, None, None)
    scope_reasons, scope_warning = method_scope(f)
    head = {
        "purpose": FACTS_PURPOSE, "ticker": f.ticker, "name": f.name, "cik": f.cik, "sic": f.sic, "sicDescription": f.sic_description,
        "fiscalYearEnd": None if ly is None else "%02d-%02d" % (ly.end.month, ly.end.day), "source": "fundamentals file (%s)" % f.source,
        "fetchedAt": f.fetched_at, "units": "the fundamentals file's own units (files written by valuekit edgar/fetch: whole USD, shares in units; hand-filled files: see their notes)", "filings": None,
    }
    notes = ["figures come from the fundamentals file's latest fiscal year (annual only): form and filing date are not recorded there, and `accn` is the "
             "first 10-K that reported the year. For filing history and interim figures run `valuekit facts <TICKER>`."]
    notes.extend(f.notes)
    return _facts_render(head, fig, scope_reasons, scope_warning, notes)


def _fact_json(f):
    if f is None:
        return None
    return {
        "value": f.val, "periodStart": None if f.start is None else ymd(f.start), "periodEnd": ymd(f.end),
        "form": f.form, "filed": None if f.filed is None else ymd(f.filed), "accn": f.accn, "concept": f.tag,
    }


def _growth_json(now, prior):
    if now is None or prior is None or not prior.val > 0:
        return None
    return {"value": R(now.val / prior.val - 1), "periodEnd": ymd(now.end), "priorPeriodEnd": ymd(prior.end)}


def _facts_runway(fig):
    """Cash runway: only when the latest reported cash-flow period burned cash. An estimate, labelled as one."""
    cfo = fig.flows["operatingCashFlow"][2]
    if cfo is None:
        return None, "not computable: no operating cash flow reported"
    capex = fig.runway_capex
    fcf = cfo.val - abs(capex.val if capex is not None else 0)
    if fcf >= 0:
        return None, "not applicable: operating cash flow minus capex is not negative in the latest reported period"
    cash = fig.cash
    if cash is None:
        return None, "not computable: no cash balance reported"
    days = coalesce(_days(cfo), 365.0)
    burn = div(-fcf * 365, days)
    years = div(cash.val, burn)
    return {
        "estimate": True,
        "basis": "cash / annualised burn; burn = -(operating cash flow - |capex|) over the latest reported cash-flow period x 365 / days in the period",
        "periodStart": None if cfo.start is None else ymd(cfo.start), "periodEnd": ymd(cfo.end), "periodDays": days,
        "operatingCashFlow": cfo.val, "capex": None if capex is None else capex.val, "freeCashFlow": fcf, "annualisedBurn": R(burn, 2),
        "cash": cash.val, "cashAsOf": ymd(cash.end), "years": R(years, 2), "months": R(years * 12, 1),
        "caveats": "an estimate, not a forecast: it ignores cash raised or spent after the cash date, undrawn credit, seasonality and any change in the burn rate"
                   + ("; capex is not reported for the period, so operating cash flow alone was used" if capex is None else ""),
    }, None


def _facts_render(head, fig, scope_reasons, scope_warning, notes):
    figures = {}
    for name, _ in FACTS_FLOW_KEYS:
        annual, quarter, latest = fig.flows[name]
        figures[name] = {"annual": _fact_json(annual), "quarter": _fact_json(quarter), "latestPeriod": _fact_json(latest)}
    figures["cash"] = _fact_json(fig.cash)
    figures["totalDebt"] = _fact_json(fig.debt)
    figures["equity"] = _fact_json(fig.equity)
    figures["sharesOutstanding"] = _fact_json(fig.shares)
    if fig.cash is not None and fig.debt is not None and fig.cash.end != fig.debt.end:
        notes.append("totalDebt is as of %s and cash as of %s: do not net them without checking the filings." % (ymd(fig.debt.end), ymd(fig.cash.end)))
    runway, runway_note = _facts_runway(fig)
    out_of_method = len(scope_reasons) > 0
    head["figures"] = figures
    head["revenueGrowth"] = {
        "annualYoY": _growth_json(fig.flows["revenue"][0], fig.prior_annual_revenue),
        "quarterYoY": _growth_json(fig.flows["revenue"][1], fig.prior_quarter_revenue),
    }
    head["cashRunway"] = runway
    head["cashRunwayNote"] = runway_note
    head["methodScope"] = {
        "status": "out-of-method" if out_of_method else "in-method",
        "reasons": list(scope_reasons),
        "warning": scope_warning,
        "next": "outside StockVal's scope: do not rate or value it. The investment-thesis skill is the only route for it." if out_of_method
                else "inside StockVal's scope: use `valuekit screen` / `valuekit evaluate`. A thesis is not a substitute for a failed value gate.",
    }
    head["notes"] = list(notes)
    head["disclaimer"] = "Descriptive facts from filings, not a valuation, rating or recommendation. Educational use only - not financial advice."
    return head


# =============================================================================================
# implied: reverse DCF. What the current price requires you to believe - never what the company is worth.
# =============================================================================================


def cmd_implied(a):
    price, shares = a.req("price"), a.req("shares")
    net_cash, rr = coalesce(a.num("net-cash"), 0.0), coalesce(a.num("rr"), 0.10)
    years = a.integer("years", 10)
    multiple_arg, growth = a.num("terminal-multiple"), a.num("terminal-growth")
    fcf_now, revenue, margin, rev_growth = a.num("fcf"), a.num("revenue"), a.num("margin-target"), a.num("revenue-growth")
    if price <= 0 or shares <= 0:
        raise UsageError("implied: --price and --shares must be positive")
    if years < 1 or years > 50:
        raise UsageError("implied: --years must be between 1 and 50")
    if rr <= 0 or rr >= 1:
        raise UsageError("implied: --rr must be between 0 and 1")
    if multiple_arg is not None and growth is not None:
        raise UsageError("implied: give --terminal-multiple or --terminal-growth, not both")
    if multiple_arg is not None and multiple_arg <= 0:
        raise UsageError("implied: --terminal-multiple must be positive")
    if growth is not None and rr - growth <= 1e-9:
        raise UsageError("implied: --terminal-growth must be below --rr")
    if revenue is None and (margin is not None or rev_growth is not None):
        raise UsageError("implied: --margin-target and --revenue-growth need --revenue")
    if revenue is not None and margin is None and rev_growth is None:
        raise UsageError("implied: --revenue needs --margin-target and/or --revenue-growth")
    if revenue is not None and revenue <= 0:
        raise UsageError("implied: --revenue must be positive")
    if margin is not None and (margin <= 0 or margin > 1):
        raise UsageError("implied: --margin-target must be above 0 and at most 1")
    if rev_growth is not None and rev_growth <= -1:
        raise UsageError("implied: --revenue-growth must be above -100%")

    cap = price * shares
    ev = cap - net_cash
    if ev <= 0:
        raise Refusal("net cash %s covers the market capitalisation %s: the price requires no future cash flow, so there is nothing to solve" % (f_num(net_cash), f_num(cap)))

    def multiple(r):
        """Terminal value in year n as a multiple of that year's free cash flow: given, or Gordon growth (1 + g) / (r - g)."""
        if growth is not None:
            return (1 + growth) / (r - growth) if r - growth > 1e-9 else None
        return coalesce(multiple_arg, 15.0)

    def fcf(r, n):
        """No free cash flow is assumed before year n, so the enterprise value compounds at rr until the terminal year."""
        m = multiple(r)
        return None if m is None else ev * pow_(1 + r, n) / m

    def cagr_to(end, start, n):
        return pow_(end / start, 1.0 / n) - 1 if is_pos(end) and is_pos(start) else None

    def revenue_at(f):
        return f / margin if f is not None and margin is not None else None

    need = fcf(rr, years)
    grid = []
    for d in (-0.02, 0.0, 0.02):
        for n in (7, 10, 15):
            r = rr + d
            f = fcf(r, n) if r > 0 else None
            grid.append({
                "rr": R(r), "years": n, "requiredFcf": R(f, 2), "impliedFcfCagr": R(cagr_to(f, fcf_now, n)),
                "requiredRevenue": R(revenue_at(f), 2), "impliedRevenueCagr": R(cagr_to(revenue_at(f), revenue, n)),
            })

    rev = None
    if revenue is not None:
        rev = {"revenueNow": revenue}
        if margin is not None:
            rev["atFcfMargin"] = {
                "fcfMargin": margin, "requiredRevenue": R(need / margin, 2), "impliedRevenueCagr": R(cagr_to(need / margin, revenue, years)),
                "revenueMultipleOfToday": R(need / margin / revenue, 2),
            }
        if rev_growth is not None:
            rev_n = revenue * pow_(1 + rev_growth, years)
            rev["atRevenueGrowth"] = {"revenueGrowth": rev_growth, "revenueInYear": R(rev_n, 2), "requiredFcfMargin": R(div(need, rev_n))}

    if is_pos(fcf_now):
        cagr_note = None
    elif fcf_now is None:
        cagr_note = "no --fcf supplied: growth from today's free cash flow is not computed"
    else:
        cagr_note = "today's free cash flow is not positive: a growth rate from it is undefined - the company must first reach break-even"
    out_write({
        "purpose": "what the current price requires you to believe - not a valuation",
        "inputs": {
            "price": price, "shares": shares, "marketCap": cap, "netCash": net_cash, "enterpriseValue": ev, "rr": rr, "years": years,
            "terminal": {"method": "growth", "terminalGrowth": growth, "multipleOfFcf": R(multiple(rr))} if growth is not None
                        else {"method": "multiple", "multipleOfFcf": coalesce(multiple_arg, 15.0)},
            "fcfNow": fcf_now,
        },
        "required": {
            "year": years, "freeCashFlow": R(need, 2), "freeCashFlowPerShare": R(need / shares),
            "fcfYieldOnTodaysMarketCap": R(need / cap),
            "impliedFcfCagr": R(cagr_to(need, fcf_now, years)),
            "impliedFcfCagrNote": cagr_note,
        },
        "revenue": rev,
        "sensitivity": grid,
        "assumptions": [
            "enterprise value = price x shares - net cash",
            "no free cash flow is paid out before the terminal year, so the whole enterprise value must compound at rr until then",
            "in the terminal year the business is worth the stated multiple of that year's free cash flow",
            "no further share issuance: dilution raises the cash flow the company must earn for today's price to hold",
        ],
        "notProvided": "No fair value, target price or expected value: this is arithmetic on the current price, not an estimate of what the company is worth.",
        "disclaimer": "Educational arithmetic, not financial advice. Whether these beliefs are reasonable is a judgement this command does not make.",
    })


# =============================================================================================
# stockval: one-off formula
# =============================================================================================


def cmd_stockval(a):
    e, apc, rr, payout = a.req("equity"), a.req("apc"), a.req("rr"), a.req("payout")
    gu = coalesce(a.num("gross-up"), 1.0)
    v = stock_val(e, apc, rr, payout, gu)
    price = a.num("price")
    sens = [{"rr": R(rr + d), "value": R(stock_val(e, apc, rr + d, payout, gu), 2)} for d in (-0.02, 0.0, 0.02) if rr + d > 0.005]
    irr, note = implied_return(e, apc, payout, price, gu) if price is not None else (None, None)
    out_write({
        "inputs": {"equityPerShare": e, "apc": apc, "rr": rr, "payout": payout, "d": R(apc * payout), "ri": R(apc - apc * payout), "grossUp": gu},
        "value": R(v, 2),
        "valueToEquity": R(v / e if e != 0 else None),
        "priceGapPct": R(div(v, price) - 1) if price is not None and price > 0 else None,
        "impliedReturn": R(irr), "impliedReturnNote": note,
        "rrSensitivity": sens,
        "rule": "APC <= 0: no earnings-based value (StockVal floored at 0)" if apc <= 0 else "APC > RR: worth more than book equity" if apc > rr else "APC < RR: worth less than book equity" if apc < rr else "APC = RR: worth book equity",
    })


# =============================================================================================
# evaluate: single-company scoring, scenarios, confidence, rating
# =============================================================================================

# (grade, required discount for BUY, premium that triggers SELL)
BANDS = [("High", 0.20, 0.25), ("Medium", 0.30, 0.35), ("Low", 0.40, 0.55), ("Very Low", INF, 0.75)]


def cmd_evaluate(a):
    if not a.positional:
        raise UsageError("evaluate: fundamentals.json required")
    amend_off, amend_arg = amendments_option(a)
    f = Fundamentals.load(a.positional[0])
    ctx = coalesce(load_opt(a.text("context")), {})
    _apply_unusual_items(f, jget(ctx, "unusualItems"))  # before the amendments, so an amendment wins
    amend_path = None if amend_off else amendments_path_for(a.positional[0], f.ticker, amend_arg)
    if amend_path is not None:
        apply_amendments(f, load_amendments(amend_path))
    price = a.num("price")
    if price is None:
        price = j_num(jget(ctx, "price"))
    if price is None:
        raise UsageError("--price required (use Alpaca get_stock_snapshot)")
    # Conservative-only context: next to --rr, a context rr may raise the required return freely, but lowers it only
    # with "userConfirmedUpward": true (a lower rr raises the value). Without --rr the context rr is the rr.
    rr_arg, rr_ctx = a.num("rr"), j_num(jget(ctx, "rr"))
    rr_given = coalesce(rr_arg, rr_ctx)
    rr_note = None
    if rr_arg is not None and rr_ctx is not None and rr_ctx > rr_arg:
        rr_given = rr_ctx
        rr_note = "context rr %s is above --rr %s: the higher (more conservative) value is used" % (f_pct(rr_ctx, 1), f_pct(rr_arg, 1))
    elif rr_arg is not None and rr_ctx is not None and rr_ctx < rr_arg:
        if _upward_confirmed(ctx):
            rr_given = rr_ctx
            rr_note = "context rr %s is below --rr %s and is used because userConfirmedUpward is set" % (f_pct(rr_ctx, 1), f_pct(rr_arg, 1))
        else:
            rr_note = ("context rr %s is below --rr %s: ignored, --rr is used (a lower rr raises the value; it needs \"userConfirmedUpward\": true "
                       "in the context after the user confirms)" % (f_pct(rr_ctx, 1), f_pct(rr_arg, 1)))
    s = a.text("asof")
    as_of = utc_date(s) if s is not None else _utcnow().replace(hour=0, minute=0, second=0, microsecond=0)
    res = evaluate_compute(f, ctx, price, coalesce(rr_given, 0.10), as_of)
    if rr_given is None:
        res["warnings"].insert(0, "rr not supplied: defaulted to 10% (plugin fallback, below McNiven's 12-16% range) - choose RR deliberately")
    if rr_note is not None:
        res["warnings"].insert(0, rr_note)
    out_write(res)


def _upward_confirmed(ctx):
    """Context adjustments that raise the value (an apcOverride above the computed base APC, an rr below --rr) apply only
    when the user has confirmed them; adjustments that lower it (thesis-sourced or not) always apply."""
    return coalesce(j_bool(jget(ctx, "userConfirmedUpward"), "userConfirmedUpward"), False)


CASH_FLOW_MAX_AGE_DAYS = 160  # a quarter plus a large filer's 10-K deadline (60 days) and some slack


def evaluate_compute(f, ctx, price, rr, as_of):
    warnings, flags = [], []
    if f.amendments:
        warnings.append(amendments_warning(f))
    warnings.extend(x for x in share_count_warnings(f) if x not in f.notes)  # the notes are listed below

    scope_reasons, scope_warning = method_scope(f)
    if scope_reasons:
        raise Refusal("out-of-method: %s: %s - outside StockVal's scope, do not rate it" % (f.ticker, "; ".join(scope_reasons)),
                      "out-of-method", scope_reasons)
    if scope_warning is not None:
        warnings.append(scope_warning)
    if len(f.years) < REVIEW_YEARS:
        warnings.append("only %d years of data; McNiven's review period is %d" % (len(f.years), REVIEW_YEARS))
    last_end = f.years[-1].end
    if last_end is None:
        raise Refusal("%s: latest fiscal year has no end date, so staleness cannot be checked; add 'end' (yyyy-MM-dd) to each year" % f.ticker)
    if total_days(as_of - last_end) > 456:
        raise Refusal("%s: latest fiscal year ends %s, more than 15 months before %s; refresh fundamentals" % (f.ticker, ymd(last_end), ymd(as_of)))
    review = take_last(f.years, REVIEW_YEARS)
    if all(y[K.UNUSUAL_ITEMS] is None for y in review):
        warnings.append("no unusual-item adjustments supplied: NROE equals reported ROE")

    incl = j_bool(jget(ctx, "payoutIncludesBuybacks"), "payoutIncludesBuybacks")
    incl_buybacks = True if incl is None else incl
    missing_core = []
    for k in K.CORE:
        yrs = [y.fy for y in review if y[k] is None]
        if yrs:
            missing_core.append("%s (FY%s)" % (k, ", FY".join(yrs)))
    if missing_core:
        warnings.append("missing core fields in the review period: %s - affected metrics are omitted, not zero-filled" % "; ".join(missing_core))
    gross_up = coalesce(j_num(jget(ctx, "frankingGrossUp")), 1.0)
    pm = per_year(f, incl_buybacks)
    nroe_all = last([m.nroe for m in pm], 10)
    nroe5 = last([m.nroe for m in pm], REVIEW_YEARS)
    roic_all = last([m.roic for m in pm], 10)
    roic5 = last([m.roic for m in pm], REVIEW_YEARS)
    e = equity_per_share(f)
    ly = f.years[-1]
    equity_usable = not roic_mode(f)
    # The returns series behind profitability, persistence, stability, the value test and APC: NROE normally; ROIC when
    # equity is too thin for NROE (NROE is then inflated, or undefined for negative equity).
    if equity_usable:
        metric, ret_all, ret5 = "NROE", nroe_all, nroe5
        if len(ret5) < 3:
            raise Refusal("%s: NROE could not be computed for 3+ years (net income missing or average equity not positive)" % f.ticker)
    elif len(roic5) >= 3:
        metric, ret_all, ret5 = "ROIC", roic_all, roic5
    elif len(nroe5) >= 3:
        metric, ret_all, ret5 = "NROE", nroe_all, nroe5  # ROIC not computable: score on NROE, but produce no StockVal
    else:
        raise Refusal("%s: equity is negative or 10%% or less of assets, and neither ROIC nor NROE could be computed for 3+ years" % f.ticker)
    payout5 = last([m.payout for m in pm], REVIEW_YEARS)
    med_ret = median(ret5)
    ret_cv = cv(ret5)
    med_payout = coalesce(median(payout5), 0.0)
    if not payout5:
        warnings.append("no dividend/buyback data: payout assumed 0, i.e. all earnings treated as reinvested - this RAISES StockVal; supply dividendsPaid/buybacks (0 if truly none)")
    elif len(payout5) < len(ret5):
        warnings.append("payout known for only %d of %d review years" % (len(payout5), len(ret5)))

    if equity_usable and med_ret > 0.60:
        warnings.append("median NROE %s is inflated by a shrunken equity base (buybacks/intangibles): StockVal likely overstates value; weigh the cross-checks" % f_pct(med_ret, 0))
    if not equity_usable:
        flags.append("LOW_OR_NEGATIVE_EQUITY: StockVal is unreliable (buybacks/intangibles shrink book equity); ROIC fallback shown, rely on cross-checks")

    # --- StockVal scenarios
    # Normal mode: E = equity/share, APC from the NROE series. ROIC fallback (equity unusable): E = invested capital/share,
    # APC from the ROIC series, and net debt/share is subtracted so the result is still an equity value per share.
    apc_override = j_num(jget(ctx, "apcOverride"))
    cap_ps, net_debt_ps = e, 0.0
    if not equity_usable:
        sh = shares_for_valuation(f)
        icps = ((ly[K.EQUITY] or 0) + (ly[K.TOTAL_DEBT] or 0) - (ly[K.CASH] or 0)) / sh if is_pos(sh) else None
        if metric == "ROIC" and is_pos(icps):
            cap_ps = icps
            net_debt_ps = ((ly[K.TOTAL_DEBT] or 0) - (ly[K.CASH] or 0)) / sh
        else:
            cap_ps = None
            warnings.append("ROIC fallback not computable (needs 3+ years of ROIC and positive invested capital): no StockVal scenarios produced")
    elif e is None:
        warnings.append("equity/share unavailable (latest equity or shares missing): no StockVal scenarios produced")
    med, sd_s, last_s, recent_s = med_ret, stdev(ret5), ret5[-1], mean_of(take_last(ret5, 2))
    # Base APC: the 5y median, haircut halfway toward the latest year when returns are falling.
    computed_apc = (med + last_s) / 2 if last_s < med else med
    apc_upward = apc_override is not None and apc_override > computed_apc
    if apc_upward and not _upward_confirmed(ctx):
        warnings.append("apcOverride %s is above the computed base APC %s: ignored, the computed APC is used (an upward override needs "
                        "\"userConfirmedUpward\": true in the context after the user confirms)" % (f_pct(apc_override, 1), f_pct(computed_apc, 1)))
        apc_override = None
    base_apc = coalesce(apc_override, computed_apc)
    bear_apc = cmax(0, cmin(min(ret_all), med - (0 if sd_s != sd_s else sd_s)))
    bull_apc = cmax(med, recent_s)
    rr_bear, rr_bull = rr + 0.02, cmax(0.04, rr - 0.01)

    def value_at(apc, r):
        return cmax(0, stock_val(cap_ps, apc, r, med_payout, gross_up) - net_debt_ps) if cap_ps is not None else None

    v_bear, v_base, v_bull = value_at(bear_apc, rr_bear), value_at(base_apc, rr), value_at(bull_apc, rr_bull)
    primary_base = v_base

    sens = [{"rr": R(rr + d), "value": R(value_at(base_apc, rr + d), 2)} for d in (-0.02, 0.0, 0.02) if rr + d > 0.02]

    # Implied return: the RR at which the (mode-appropriate) base value equals the price.
    implied, implied_note = None, None
    if not is_pos(cap_ps) or base_apc <= 0:
        implied_note = "undefined: no positive capital base or APC"
    else:
        def gap_at(r):
            return stock_val(cap_ps, base_apc, r, med_payout, gross_up) - net_debt_ps - price

        if gap_at(0.005) < 0:
            implied_note = "below 0.5%: price exceeds value at any sensible required return"
        elif gap_at(1.0) > 0:
            implied_note = "above 100%"
        else:
            implied = bisect(gap_at, 0.005, 1.0)

    # --- Cross-checks
    shares = shares_for_valuation(f)
    fcf3 = last([m.fcf for m in pm], 3)
    oe = owner_earnings(f, warnings)
    fcf_ps = oe.value / shares if oe is not None and is_pos(shares) else None
    # One year can be unusual (working capital, a tax or legal payment), so the 3-year median is shown beside it.
    oe3 = last([m.fcf - abs(y[K.SHARE_BASED_COMP] or 0) if m.fcf is not None else None for m, y in zip(pm, f.years)], 3)
    fcf_ps3 = median(oe3) / shares if len(oe3) == 3 and is_pos(shares) else None
    if fcf_ps is not None and is_pos(fcf_ps3) and not 2 / 3.0 <= fcf_ps / fcf_ps3 <= 1.5:
        warnings.append("owner earnings a share (%s) are %s times their 3-year median (%s): the DCF starts from the latest twelve months, so check that "
                        "nothing one-off (working capital, a tax or legal payment, a capex peak) drives them"
                        % (f_fixed(fcf_ps, 2), f_fixed(fcf_ps / fcf_ps3, 1), f_fixed(fcf_ps3, 2)))
    if oe is not None and oe.end is not None and total_days(as_of - oe.end) > CASH_FLOW_MAX_AGE_DAYS:
        warnings.append("the owner-earnings DCF starts from cash flows to %s, and a newer 10-Q or 10-K is probably out by %s: re-fetch, or add `interim` "
                        "to a hand-filled file" % (ymd(oe.end), ymd(as_of)))
    sust_g = clamp(base_apc * (1 - med_payout), 0, 0.15)
    dcf_value = dcf(fcf_ps, sust_g, rr) if fcf_ps is not None else None
    implied_growth = None
    if is_pos(fcf_ps):
        implied_growth = bisect(lambda g: coalesce(dcf(fcf_ps, g, rr), NAN) - price, -0.5, 0.6)
    multiples = j_num(jget(jget(ctx, "crossChecks"), "multiplesValue"))
    models = [x for x in (primary_base, dcf_value, multiples) if is_pos(x)]
    if fcf_ps is not None and fcf_ps <= 0 and not f.is_financial and models:
        models.append(0.0)  # "worth nothing on its cash flow" is disagreement, not a missing model
        warnings.append("owner earnings are not positive: the DCF gives no value and counts as 0 in the model agreement")
    agreement = clamp(1 - coalesce(cv(models), 1), 0, 1) if len(models) >= 2 else 0.5
    if len(models) < 2:
        warnings.append("fewer than two valuation models available: model agreement set to a neutral 0.5")

    # --- Forensics
    pf = piotroski(f)
    z, zone, z_note = altman_z(f, price)
    m, m_parts, m_note = beneish_m(f)
    if z_note is not None:
        warnings.append(z_note)
    if m_note is not None:
        warnings.append("Beneish: %s" % m_note)

    # --- Price risk
    closes, ppy, series_problem = price_series(coalesce(jget(ctx, "priceHistory"), jget(ctx, "weeklyCloses")), f.ticker)
    if series_problem is not None:
        warnings.append(series_problem)
    mdd = max_drawdown(closes)
    vol = annual_vol(closes, ppy)
    if not closes:
        warnings.append("no price history supplied: volatility/drawdown omitted")

    # --- Sub-scores (0-100, None = unavailable and re-weighted away)
    q = jget(ctx, "qualitative")

    def rub(k):  # 0-5 rubric -> 0-100
        v = j_num(jget(q, k))
        return clamp(v, 0, 5) / 5 * 100 if v is not None else None

    spread_pts = (med_ret - rr) * 100
    s_profit = pmap(spread_pts, (0, 0), (5, 50), (15, 100)) * (cmax(0.5, 1 - (ret_cv - 0.35)) if ret_cv is not None and ret_cv > 0.35 else 1)
    mos = (primary_base - price) / primary_base if is_pos(primary_base) else None
    s_value = pmap(mos, (-0.15, 0), (0, 40), (0.40, 100)) if mos is not None else 0
    years_above = sum(1 for x in ret_all if x > rr)
    persistence = years_above / float(len(ret_all)) * 100
    s_quality = avg(persistence, avg(rub("moat"), rub("runway")))
    nd_fcf = None
    if not f.is_financial and fcf3 and ly[K.TOTAL_DEBT] is None:
        warnings.append("totalDebt missing for the latest year: net debt/FCF not scored")
    elif not f.is_financial and fcf3:
        nd = ly[K.TOTAL_DEBT] - (ly[K.CASH] or 0)
        nd_fcf = nd / fcf3[-1] if fcf3[-1] > 0 else 99.0 if nd > 0 else -1.0  # 99 = debt with no FCF, -1 = net cash
    s_fin = avg(pf.score * 100 / 9.0 if pf.score is not None else None,
                {"safe": 100.0, "grey": 50.0, "distress": 0.0}.get(zone),
                pmap(nd_fcf, (0, 100), (4, 0)) if nd_fcf is not None else None)
    eps_vals = [x.equity_per_share for x in pm if is_pos(x.equity_per_share)]
    eps_cagr = cagr(eps_vals[0], eps_vals[-1], len(eps_vals) - 1) if len(eps_vals) >= 3 else None
    revs = [y[K.REVENUE] for y in f.years if is_pos(y[K.REVENUE])]
    rev_cagr = cagr(revs[0], revs[-1], len(revs) - 1) if len(revs) >= 3 else None

    def gmap(g):
        return pmap(g, (-0.05, 0), (0, 25), (0.15, 100))

    s_growth = avg(gmap(eps_cagr) if eps_cagr is not None else None, gmap(rev_cagr) if rev_cagr is not None else None,
                   gmap(base_apc * (1 - med_payout)), rub("tam"))
    shs = [y[K.SHARES_DILUTED] for y in f.years if is_pos(y[K.SHARES_DILUTED])]
    share_cagr = cagr(shs[0], shs[-1], len(shs) - 1) if len(shs) >= 3 else None
    s_mgmt = avg(rub("capitalAllocation"), rub("management"), pmap(share_cagr, (-0.03, 100), (0, 60), (0.03, 0)) if share_cagr is not None else None)
    news = jget(ctx, "news")
    news_score = j_num(jget(news, "score"))
    s_news = (clamp(news_score, -100, 100) + 100) / 2 if news_score is not None else None
    s_risk = avg(pmap(m, (-2.22, 100), (-1.78, 0)) if m is not None else None,
                 pmap(mdd, (0.10, 100), (0.60, 0)) if mdd is not None else None,
                 pmap(vol, (0.15, 100), (0.60, 0)) if vol is not None else None)

    def rubric_text(k):
        return opt(f_num, j_num(jget(q, k)))

    subs = [
        ("profitabilityVsHurdle", 20.0, s_profit,
         "5y median %s %s vs RR %s (spread %s pts), CV %s" % (metric, f_pct(med_ret, 1), f_pct(rr, 1), f_fixed(spread_pts, 1), opt(f_fixed, ret_cv, 2))),
        ("valuationMarginOfSafety", 20.0, s_value,
         "base value %s vs price %s: margin of safety %s" % (f_fixed(primary_base, 2), f_fixed(price, 2), f_pct(mos, 1)) if mos is not None else "no positive base value"),
        ("businessQualityMoat", 15.0, s_quality,
         "%s > RR in %d/%d years; moat %s/5, runway %s/5" % (metric, years_above, len(ret_all), rubric_text("moat"), rubric_text("runway"))),
        ("financialStrength", 15.0, s_fin,
         "Piotroski %s/9, Altman %s (%s), net debt/FCF %s" % ("n/a" if pf.score is None else pf.score, opt(f_fixed, z, 2), zone, opt(f_fixed, nd_fcf, 1))),
        ("growthReinvestment", 10.0, s_growth,
         "equity/share CAGR %s, revenue CAGR %s, sustainable growth %s" % (opt(f_pct, eps_cagr, 1), opt(f_pct, rev_cagr, 1), f_pct(base_apc * (1 - med_payout), 1))),
        ("managementCapitalAllocation", 10.0, s_mgmt,
         "share count CAGR %s; capital allocation %s/5, management %s/5" % (opt(f_pct, share_cagr, 1), rubric_text("capitalAllocation"), rubric_text("management"))),
        ("newsCatalystSentiment", 5.0, s_news, "net classified news score %s" % f_fixed(news_score, 0) if news_score is not None else "no news input"),
        ("riskForensic", 5.0, s_risk,
         "Beneish M %s, max drawdown %s, volatility %s" % (opt(f_fixed, m, 2), opt(f_pct, mdd, 0), opt(f_pct, vol, 0))),
    ]
    available = [s for s in subs if s[2] is not None]
    composite = total(w * s for _, w, s, _ in available) / total(w for _, w, _, _ in available)

    # --- Overrides
    # A red flag is a string, or {text, source, date} (the form thesis-sourced flags use, so each one is cited).
    red_flags_node = jget(news, "redFlags")
    red_flags = []
    if isinstance(red_flags_node, list):
        for x in red_flags_node:
            if x is None:
                raise null_ref()
            if not isinstance(x, dict):
                red_flags.append(node_str(x))
                continue
            src, date = j_str(x.get("source")), j_str(x.get("date"))
            blank = [c is None or c.strip() == "" for c in (src, date)]
            cite = ", ".join(c for c, b in zip((src, date), blank) if not b)
            if any(blank):
                warnings.append("news.redFlags[%d]: a red flag needs both source and date - cite it" % len(red_flags))
            red_flags.append(coalesce(j_str(x.get("text")), "(no text)") + (" (%s)" % cite if cite else ""))
    rv = j_bool(jget(ctx, "overridesReviewed"), "overridesReviewed")
    reviewed = False if rv is None else rv
    beneish_flag, distress = m is not None and m > -1.78, zone == "distress"
    if beneish_flag:
        flags.append("BENEISH_FLAG: M = %s > -1.78 - manual review of accruals/receivables required" % f_fixed(m, 2))
    if distress:
        flags.append("ALTMAN_DISTRESS: Z = %s < 1.81" % f_fixed(z, 2))
    for rf in red_flags:
        flags.append("RED_FLAG: %s" % rf)
    override_active = (beneish_flag or distress or bool(red_flags)) and not reviewed
    if override_active:
        composite = cmin(composite, 49)

    # --- Confidence: data completeness, NROE stability, model agreement and news certainty, equally weighted.
    field_completeness = mean_of([sum(1 for k in K.CORE if y[k] is not None) / float(len(K.CORE)) for y in review])
    completeness = field_completeness * cmin(1, len(f.years) / 5.0) * (len(available) / float(len(subs)) * 0.3 + 0.7)
    stability = clamp(1 - ret_cv, 0, 1) if ret_cv is not None else 0.5
    nu = lower_inv(coalesce(j_str(jget(news, "uncertainty")), "medium"))
    news_cert = {"low": 0.85, "high": 0.30, "extreme": 0.10}.get(nu, 0.60)
    confidence = 100 * (completeness + stability + agreement + news_cert) / 4
    if not equity_usable:
        confidence = cmin(confidence, 54)  # never better than Low when StockVal itself is unreliable
    grade, buy_discount, sell_premium = BANDS[0] if confidence >= 75 else BANDS[1] if confidence >= 55 else BANDS[2] if confidence >= 35 else BANDS[3]

    # --- Rating
    ret_last2 = take_last(ret5, 2)
    if not payout5:
        critical_gap = "payout is unknown (assumed 0, which inflates value)"
    elif not f.is_financial and ly[K.TOTAL_DEBT] is None:
        critical_gap = "latest-year totalDebt is unknown"
    else:
        critical_gap = None
    value_test_fails = len(ret_last2) == 2 and all(x < rr for x in ret_last2)
    premium = price / primary_base - 1 if is_pos(primary_base) else None
    discount_ok = mos is not None and mos >= buy_discount
    reasons = []
    if premium is not None and premium >= sell_premium:
        rating = "SELL"
        reasons.append("price %s above base value (SELL threshold %s at %s confidence)" % (f_pct(premium, 0), f_pct(sell_premium, 0), grade))
    elif value_test_fails:
        rating = "SELL"
        reasons.append("%s below RR for 2 consecutive years: McNiven's value test fails" % metric)
    elif (distress or red_flags) and not reviewed:
        rating = "SELL"
        reasons.append("distress or red-flag override is active (set overridesReviewed after human review)")
    elif composite >= 70 and discount_ok and not override_active and critical_gap is not None:
        rating = "HOLD"
        reasons.append("would qualify for BUY, but %s - fill the data and re-run" % critical_gap)
    elif composite >= 70 and discount_ok and not override_active:
        rating = "BUY"
        reasons.append("score %s >= 70 and discount %s >= required %s at %s confidence" % (f_fixed(composite, 0), f_pct(mos, 0), f_pct(buy_discount, 0), grade))
    else:
        rating = "HOLD"
        if composite < 70:
            reasons.append("score %s < 70" % f_fixed(composite, 0))
        if mos is not None and mos < buy_discount:
            reasons.append("Very Low confidence: watchlist only, no BUY" if math.isinf(buy_discount) else "discount %s < required %s" % (f_pct(mos, 0), f_pct(buy_discount, 0)))
        if override_active:
            reasons.append("forensic override caps the score at 49 pending review")
    if is_pos(primary_base):
        community = "BUY" if price < primary_base * 0.85 else "REDUCE" if price > primary_base * 1.15 else "HOLD"
    else:
        community = "n/a"

    hist = []
    for i in range(max(0, len(f.years) - 10), len(f.years)):
        y, mt = f.years[i], pm[i]
        hist.append({
            "fy": y.fy, "nroe": R(mt.nroe), "payout": R(mt.payout), "equityPerShare": R(mt.equity_per_share, 2),
            "roic": R(mt.roic), "debtToEquity": R(mt.debt_to_equity), "interestCover": R(mt.interest_cover, 1),
            "fcf": mt.fcf, "grossMargin": R(mt.gross_margin), "operatingMargin": R(mt.operating_margin),
            "revenue": y[K.REVENUE], "netIncome": y[K.NET_INCOME], "unusualItems": y[K.UNUSUAL_ITEMS],
        })

    def vs_price(v):
        return R(div(v, price) - 1) if v is not None else None

    if apc_override is not None:
        apc_source = "user override (upward, user-confirmed)" if apc_upward else "user override"
    elif last_s < med:
        apc_source = "median haircut toward latest (falling %s)" % metric
    else:
        apc_source = "5y median %s" % metric
    if equity_usable and cap_ps is None:
        method = "none (equity/share unavailable)"
    elif equity_usable:
        method = "StockVal (McNiven)"
    elif cap_ps is None:
        method = "none (equity unusable and ROIC fallback not computable)"
    else:
        method = "ROIC-based StockVal fallback (equity unusable): E = invested capital/share, APC = ROIC, minus net debt/share"

    res = {
        "ticker": f.ticker, "name": f.name, "asOf": ymd(as_of), "price": price,
        "latestFiscalYearEnd": ymd(ly.end), "dataSource": f.source, "dataFetchedAt": f.fetched_at,
        "rating": rating, "ratingReasons": reasons,
        "communityBandRating": community,
        "score": R(composite, 1),
        "confidence": {
            "value": R(confidence, 1), "grade": grade,
            "requiredDiscountForBuy": None if math.isinf(buy_discount) else buy_discount,
            "premiumForSell": sell_premium,
            "components": {"dataCompleteness": R(completeness), "nroeStability": R(stability), "modelAgreement": R(agreement), "newsCertainty": news_cert},
            "meaning": "confidence in model inputs, not the probability that the rating is right",
        },
        "valuation": {
            "method": method,
            "equityPerShare": R(e, 2), "rr": rr, "payoutMedian": R(med_payout), "payoutIncludesBuybacks": incl_buybacks,
            "returnsMetric": metric,
            "nroeMedian5y": R(median(nroe5)), "nroeLatest": R(nroe5[-1] if nroe5 else None), "nroeCv": R(cv(nroe5)), "nroeTrendPerYear": R(slope(nroe5)),
            "scenarios": {
                "bear": {"apc": R(bear_apc), "rr": R(rr_bear), "value": R(v_bear, 2), "vsPrice": vs_price(v_bear)},
                "base": {"apc": R(base_apc), "rr": R(rr), "value": R(v_base, 2), "vsPrice": vs_price(v_base), "apcSource": apc_source},
                "bull": {"apc": R(bull_apc), "rr": R(rr_bull), "value": R(v_bull, 2), "vsPrice": vs_price(v_bull)},
            },
            "baseValueUsed": R(primary_base, 2),
            "upsidePct": vs_price(v_bull), "baseGapPct": vs_price(primary_base), "downsidePct": vs_price(v_bear),
            "priceRiskDownsidePct": R(-mdd if mdd is not None else None),
            "marginOfSafety": R(mos),
            "impliedReturn": R(implied), "impliedReturnNote": implied_note,
            "rrSensitivity": sens,
        },
        "crossChecks": {
            "ownerEarningsDcf": R(dcf_value, 2), "dcfStartingGrowth": R(sust_g), "fcfPerShare": R(fcf_ps, 2), "fcfPerShare3yMedian": R(fcf_ps3, 2),
            "fcfBasis": None if oe is None else {
                "period": oe.period, "periodEnd": None if oe.end is None else ymd(oe.end), "operatingCashFlow": oe.cfo, "capex": oe.capex,
                "shareBasedCompensation": oe.sbc, "ownerEarnings": oe.value,
            },
            "reverseDcfImpliedGrowth": R(implied_growth), "multiplesValue": multiples,
        },
        "subScores": [{"name": k, "weight": w, "score": R(s, 1), "evidence": ev} for k, w, s, ev in subs],
        "forensics": {
            "piotroskiF": pf.score, "piotroskiSignalsTested": pf.tested,
            "piotroskiSignals": dict(pf.signals),
            "altmanZ": R(z, 2), "altmanZone": zone,
            "beneishM": R(m, 2), "beneishParts": {k: R(v, 3) for k, v in m_parts.items()},
        },
        "priceRisk": {"annualVolatility": R(vol), "maxDrawdown": R(mdd), "observations": len(closes), "barsPerYear": ppy},
        "history": hist,
        "flags": flags,
        "warnings": warnings + f.notes,
        "disclaimer": "Educational model output, not financial advice. Values are conditional on APC and RR assumptions and are highly sensitive to RR.",
    }
    if f.amendments:
        res = _insert_after(res, "dataFetchedAt", "amendments", amendments_json(f))
    return res


def _insert_after(d, after, key, value):
    """JsonObject.Insert(IndexOf(after) + 1, key, value)."""
    out = {}
    for k, v in d.items():
        out[k] = v
        if k == after:
            out[key] = value
    return out


def _apply_unusual_items(f, n):
    """Deprecated: ctx.unusualItems { "2023": 1.2e9, ... } after-tax, positive = gain to remove from earnings. Still applied;
    <T>.amendments.json (with source and date) is the way to record unusual items, and wins over this."""
    if not isinstance(n, dict):
        return
    f.notes.append("context.unusualItems is deprecated: record unusual items in <T>.amendments.json with source and date")
    for key, value in n.items():
        yr = next((y for y in f.years if y.fy == key), None)
        v = j_num(value)
        if yr is None:
            f.notes.append("unusualItems key '%s' matches no fiscal year (valid keys: %s) - ignored" % (key, ", ".join(y.fy for y in f.years)))
        elif v is not None:
            yr[K.UNUSUAL_ITEMS] = v
        else:
            f.notes.append("unusualItems['%s'] = '%s' is not a number - ignored" % (key, node_str(value) or ""))


# =============================================================================================
# screen: hard gates + ranking over many fundamentals files
# =============================================================================================


def _json_files(p):
    """Directory.GetFiles(p, "*.json") sorted ordinally, as valuekit.cs does: readdir order differs between file systems.
    <T>.amendments.json files beside the fundamentals are not fundamentals."""
    return sorted(os.path.join(p, e.name) for e in os.scandir(p)
                  if e.is_file() and fnmatch.fnmatchcase(e.name, "*.json") and not is_amendments_file(e.name))


def cmd_screen(a):
    files = [f for p in a.positional for f in (_json_files(p) if os.path.isdir(p) else [p])]
    if not files:
        raise UsageError("screen: at least one fundamentals file or directory required")
    prices_path = a.text("prices")
    if prices_path is None:
        raise UsageError("--prices required (save Alpaca get_stock_snapshot output)")
    prices = latest_prices(load_opt(prices_path))
    rr_given = a.num("rr") is not None
    rr_default, band_pct = coalesce(a.num("rr"), 0.10), coalesce(a.num("band"), 0.15)
    rr_path = a.text("rr-overrides")
    rr_overrides = load_opt(rr_path)  # {"TICKER": 0.14}
    if rr_path is not None and not isinstance(rr_overrides, dict):
        raise UsageError('--rr-overrides: %s must be a JSON object of ticker to required return, e.g. {"KO": 0.12}' % rr_path)
    s = a.text("asof")
    as_of = utc_date(s) if s is not None else _utcnow().replace(hour=0, minute=0, second=0, microsecond=0)
    amend_off, amend_arg = amendments_option(a)
    # One --amendments file serves only the fundamentals with its ticker; a directory or the default pairs files by name.
    amend_file = load_amendments(amend_arg) if amend_arg is not None and not os.path.isdir(amend_arg) else None

    rows = []
    for file in files:
        try:
            f = Fundamentals.load(file)
        except Exception as ex:  # noqa: BLE001 - a bad file becomes an error row, as in C#
            rows.append({"file": file, "status": "error", "reasons": [message_of(ex)]})
            continue
        if amend_off:
            doc = None
        elif amend_file is not None:
            doc = amend_file if amendments_for(amend_file, f) else None
        else:
            ap = amendments_path_for(file, f.ticker, amend_arg)
            doc = load_amendments(ap) if ap is not None else None
        if doc is not None:
            try:
                apply_amendments(f, doc)
            except Refusal as ex:
                rows.append({"ticker": f.ticker, "file": file, "status": "error", "reasons": [str(ex)]})
                continue
        rr = coalesce(j_num(jget(rr_overrides, f.ticker)), rr_default)
        rows.append(_screen_one(f, prices.get(f.ticker), rr, band_pct, as_of))

    # Rank: (spread x margin of safety) for shortlist; Greenblatt combined rank as tie-break.
    scored = [r for r in rows if r.get("status") in ("shortlist", "watchlist")]

    def rank_by(key):
        order = sorted(range(len(scored)), key=lambda i: coalesce(j_num(scored[i].get(key)), -sys.float_info.max), reverse=True)
        return {i: pos for pos, i in enumerate(order)}

    ey_rank, roc_rank = rank_by("earningsYield"), rank_by("returnOnCapital")
    for i, r in enumerate(scored):
        r["greenblattRank"] = ey_rank[i] + roc_rank[i] + 2
    status_order = {"shortlist": 0, "watchlist": 1, "rejected": 2, "out-of-method": 3, "stale": 4}
    ordered = sorted(rows, key=lambda r: (status_order.get(r.get("status"), 5),
                                          -coalesce(j_num(r.get("rankKey")), -sys.float_info.max),
                                          coalesce(j_num(r.get("greenblattRank")), sys.float_info.max),
                                          str(r.get("ticker") or "")))

    out_write({
        "asOf": ymd(as_of), "rrDefault": rr_default, "priceBand": band_pct,
        "notes": [] if rr_given else ["rr not supplied: defaulted to 10% (plugin fallback, below McNiven's 12-16% range)"],
        "counts": {
            "screened": len(rows), "shortlist": sum(1 for r in rows if r.get("status") == "shortlist"),
            "watchlist": sum(1 for r in rows if r.get("status") == "watchlist"), "rejected": sum(1 for r in rows if r.get("status") == "rejected"),
            "outOfMethod": sum(1 for r in rows if r.get("status") == "out-of-method"),
            "stale": sum(1 for r in rows if r.get("status") == "stale"),
        },
        "results": ordered,
        "disclaimer": "Screen output is a research shortlist, not a recommendation. Gate thresholds other than NROE > RR are mainstream fallbacks, not McNiven's own rules.",
    })


def _screen_one(f, price, rr, band, as_of):
    fails, warns = [], []
    row = {"ticker": f.ticker, "name": f.name, "rr": rr, "price": price}
    if f.amendments:
        row["amendments"] = amendments_json(f)
        warns.append(amendments_warning(f))
    warns.extend(share_count_warnings(f))
    scope_reasons, scope_warning = method_scope(f)
    if scope_warning is not None:
        warns.append(scope_warning)
    if scope_reasons:
        # Outside StockVal's scope: not a gate failure, so neither rejected nor ranked - and never rated.
        row["status"] = "out-of-method"
        row["reasons"] = scope_reasons
        row["warnings"] = warns
        return row
    # The same 15-month rule as evaluate: stale fundamentals are neither ranked nor rejected on their merits.
    last_end = f.years[-1].end
    if last_end is None:
        stale_reason = "latest fiscal year has no end date, so staleness cannot be checked; add 'end' (yyyy-MM-dd) to each year"
    elif total_days(as_of - last_end) > 456:
        stale_reason = "latest fiscal year ends %s, more than 15 months before %s; refresh fundamentals" % (ymd(last_end), ymd(as_of))
    else:
        stale_reason = None
    if stale_reason is not None:
        row["status"] = "stale"
        row["reasons"] = [stale_reason]
        row["warnings"] = warns
        return row

    pm = per_year(f, True)
    use_roic = roic_mode(f)
    series = last([m.roic if use_roic else m.nroe for m in pm], REVIEW_YEARS)
    ly = f.years[-1]
    row["metricUsed"] = "ROIC (fallback: equity too small/negative for NROE)" if use_roic else "NROE"
    if len(series) < 3:
        row["status"] = "rejected"
        row["reasons"] = ["cannot compute %s for 3+ years" % ("ROIC" if use_roic else "NROE")]
        return row

    med, s_cv, above = median(series), cv(series), sum(1 for x in series if x > rr)
    row["medianReturn5y"] = R(med)
    row["cv"] = R(s_cv)
    row["yearsAboveRr"] = "%d/%d" % (above, len(series))
    if med <= rr:
        fails.append("value creation: median %s <= RR %s" % (f_pct(med, 1), f_pct(rr, 1)))
    if above < len(series) - 1:
        fails.append("persistence: above RR in only %d/%d years" % (above, len(series)))
    if s_cv is not None and s_cv > 0.35:
        fails.append("persistence: CV %s > 0.35" % f_fixed(s_cv, 2))
    if use_roic:
        warns.append("equity/assets <= 10% or negative: StockVal unreliable, ROIC fallback used")
    elif med > 0.60:
        warns.append("median NROE %s is inflated by a shrunken equity base (buybacks/intangibles): StockVal will overstate value - check ROIC and cross-checks" % f_pct(med, 0))

    pf = piotroski(f)
    row["piotroskiF"] = pf.score
    if pf.score is None:
        warns.append("Piotroski not computable (%d/9 signals testable): strength gate not tested" % pf.tested)
    if f.is_financial:
        if pf.score is not None and pf.score < 7:
            warns.append("Piotroski F %d (not gated: several signals do not apply to financials)" % pf.score)
    elif pf.score is not None and pf.score <= 3:
        fails.append("Piotroski F %d <= 3" % pf.score)
    elif pf.score is not None and pf.score < 7:
        warns.append("Piotroski F %d < 7" % pf.score)
    if price is not None:
        z, zone, z_note = altman_z(f, price)
        if z is None and not f.is_financial:
            warns.append("Altman Z not tested: %s" % z_note)
        row["altmanZ"] = R(z, 2)
        if zone == "distress":
            fails.append("Altman Z %s < 1.81 (distress)" % f_fixed(z, 2))
        elif zone == "grey":
            warns.append("Altman Z %s in grey zone" % f_fixed(z, 2))
    m, _, m_note = beneish_m(f)
    row["beneishM"] = R(m, 2)
    if m is None:
        warns.append("Beneish M not tested: %s" % m_note)
    if m is not None and m > -1.78:
        warns.append("Beneish M %s > -1.78: manual review" % f_fixed(m, 2))

    fcf, net_debt = pm[-1].fcf, (ly[K.TOTAL_DEBT] or 0) - (ly[K.CASH] or 0)
    if not f.is_financial and (fcf is None or ly[K.TOTAL_DEBT] is None):
        warns.append("leverage gate not tested: %s" % ("FCF unavailable (cfo or capex missing)" if fcf is None else "totalDebt missing"))
    elif not f.is_financial:
        if fcf > 0:
            row["netDebtToFcf"] = R(net_debt / fcf, 2)
            if net_debt / fcf >= 3:
                fails.append("leverage: net debt/FCF %s >= 3" % f_fixed(net_debt / fcf, 1))
        elif net_debt > 0:
            fails.append("leverage: net debt with non-positive FCF")

    # Base StockVal (same base-APC rule as evaluate).
    payout_years = last([x.payout for x in pm], REVIEW_YEARS)
    payout = coalesce(median(payout_years), 0.0)
    if not payout_years:
        warns.append("no dividend/buyback data: payout assumed 0, which inflates StockVal")
    latest = series[-1]
    base_apc = (med + latest) / 2 if latest < med else med
    value = None
    shares = shares_for_valuation(f)
    e = equity_per_share(f)
    if not use_roic and e is not None:
        value = stock_val(e, base_apc, rr, payout)
    elif use_roic and is_pos(shares):
        icps = ((ly[K.EQUITY] or 0) + (ly[K.TOTAL_DEBT] or 0) - (ly[K.CASH] or 0)) / shares
        if icps > 0:
            value = stock_val(icps, base_apc, rr, payout) - net_debt / shares
    row["stockVal"] = R(value, 2)
    gap = (value - price) / value if is_pos(value) and price is not None else None
    row["marginOfSafety"] = R(gap)

    # Greenblatt inputs: earnings yield (EBIT/EV) and return on capital (EBIT / (net working capital + PP&E)).
    ebit = ly[K.OPERATING_INCOME]
    if ebit is not None and price is not None and is_pos(shares):
        ev = price * shares + net_debt
        row["earningsYield"] = R(ebit / ev) if ev > 0 else None
        nwc = (ly[K.CURRENT_ASSETS] or 0) - (ly[K.CURRENT_LIABILITIES] or 0) - (ly[K.CASH] or 0)
        cap = cmax(0, nwc) + (ly[K.PPE] or 0)
        row["returnOnCapital"] = R(ebit / cap) if cap > 0 else None

    if fails:
        status = "rejected"
    elif price is None:
        status = "watchlist"
        warns.append("no price supplied")
    elif not is_pos(value):
        status = "watchlist"
        warns.append("no positive StockVal value (missing equity/shares or negative returns): price gate not tested")
    elif gap is not None and gap >= band:
        status = "shortlist"
    else:
        status = "watchlist"
        warns.append("quality passes but price is not %s below value" % f_pct(band, 0))
    row["status"] = status
    row["rankKey"] = R((med - rr) * cmax(coalesce(gap, 0), 0.01 if status == "shortlist" else 0.0) + ((med - rr) if status == "watchlist" else 0), 6)
    row["reasons"] = fails
    row["warnings"] = warns
    return row


# =============================================================================================
# retro: checks recorded predictions against what happened (prices from bars, fundamentals from newer files)
# =============================================================================================

RETRO_OPS = ["ge", "gt", "le", "lt", "eq"]
RETRO_PRICE_METRICS = ["price", "totalReturn", "excessReturn"]
RETRO_VERDICTS = ["SUPPORTED", "REJECTED", "PENDING", "INCONCLUSIVE", "JUDGE"]
RETRO_TESTS = ["touch", "at"]
RETRO_MAX_STALE_DAYS = 7  # a deciding close older than this before the deadline cannot decide (weekly bars stay within it)

RetroClaim = namedtuple("RetroClaim", "id text metric op target by test")
RetroPrediction = namedtuple("RetroPrediction", "file id ticker action kind made_at review_by price_at_call benchmark benchmark_at_call claims")
RetroVerdict = namedtuple("RetroVerdict", "name value date note")


def _is_judge(c):
    return c.metric is None or c.metric == "text"


def _retro_default_test(metric, op):
    """A price target reached is a hit (touch); returns, excess returns and every le/lt claim ("stays below", "underperforms")
    are judged at the deadline (at), so a mid-horizon blip does not count."""
    return "touch" if metric == "price" and op in ("ge", "gt") else "at"


def cmd_retro(a):
    """Reads prediction records (shared/templates/prediction.example.json) and measures each against the bars and, for
    fundamentals claims, a newer fundamentals file (amendments applied as in evaluate). Mechanical verdicts only: text
    claims are left to the agent as JUDGE. Measures past calls; it never recommends anything."""
    files = [f for p in a.positional for f in (sorted(os.path.join(p, e.name) for e in os.scandir(p)
                                                      if e.is_file() and fnmatch.fnmatchcase(e.name, "*.json"))
                                               if os.path.isdir(p) else [p])]
    if not files:
        raise UsageError("retro: at least one prediction file or directory required")
    if not a.all("bars"):
        raise UsageError("--bars required (`valuekit bars` output or saved Alpaca get_stock_bars data)")
    s = a.text("asof")
    as_of = (utc_date(s) if s is not None else _utcnow()).replace(hour=0, minute=0, second=0, microsecond=0)
    rr = coalesce(a.num("rr"), 0.10)
    fund_dir = a.text("fundamentals")
    if fund_dir is not None and not os.path.isdir(fund_dir):
        raise UsageError("--fundamentals: '%s' is not a directory" % fund_dir)
    amend = amendments_option(a)
    preds = [_retro_load(f) for f in files]
    bars = read_bars(*[parse_json(read_all_text(p)) for p in a.all("bars")])

    notes = [
        "price-only returns: dividends are not included (totalReturn = priceNow / priceAtCall - 1)",
        "prices are the last close on or before each date in the supplied bars; bars without timestamps are ignored",
        "maxDrawdown runs from priceAtCall through every close since madeAt",
        "reviewStatus: not-yet before reviewBy, due up to 30 days after it, overdue later",
        "claims without a mechanical metric get verdict JUDGE: the agent judges them, citing evidence",
        "test touch: met at any close from madeAt to min(by, asOf), the first such close is the evidence; "
        "test at: the value at the last close on or before by, decided only once by has passed (PENDING before); "
        "default touch for price ge/gt, at for everything else",
        "fundamentals claims use the latest fiscal year ending after madeAt and on or before by (fiscal-year end, not filing date)",
    ]
    funds = {}
    out_preds, counted = [], []
    for p in preds:
        o, counts = _retro_one(p, bars, as_of, rr, fund_dir, amend, funds, notes)
        out_preds.append(o)
        counted.append((p.action if p.action is not None else "UNSPECIFIED", counts))

    def tally(cs, predictions):
        o = {"predictions": predictions}
        for v in RETRO_VERDICTS:
            o[v.lower()] = sum(c[v] for c in cs)
        sup, rej = sum(c["SUPPORTED"] for c in cs), sum(c["REJECTED"] for c in cs)
        o["hitRate"] = R(sup / (sup + rej)) if sup + rej > 0 else None
        return o

    totals = tally([c for _, c in counted], len(counted))
    actions = sorted({act for act, _ in counted})
    totals["byAction"] = {act: tally([c for x, c in counted if x == act], sum(1 for x, _ in counted if x == act)) for act in actions}
    out_write({
        "asOf": ymd(as_of),
        "predictions": out_preds,
        "totals": totals,
        "notes": notes,
        "disclaimer": "A measurement of past calls for learning, not advice. hitRate = supported / (supported + rejected) mechanical claims.",
    })


def _retro_one(p, bars, as_of, rr, fund_dir, amend, funds, notes):
    series = _retro_dated(bars, p.ticker)
    if not series:
        notes.append("%s: no dated bars for %s - price and return claims are INCONCLUSIVE" % (p.id, p.ticker))
    now = _retro_at(series, as_of)
    total_return = now[1] / p.price_at_call - 1 if now is not None else None
    bench = []
    if p.benchmark is not None and p.benchmark_at_call is not None:
        bench = _retro_dated(bars, p.benchmark)
        if not bench:
            notes.append("%s: no dated bars for benchmark %s - excess return is INCONCLUSIVE" % (p.id, p.benchmark))
    elif p.benchmark is not None or p.benchmark_at_call is not None:
        notes.append("%s: excess return needs both benchmark and benchmarkAtCall" % p.id)
    bench_now = _retro_at(bench, as_of)
    bench_return = bench_now[1] / p.benchmark_at_call - 1 if bench_now is not None else None
    excess = total_return - bench_return if total_return is not None and bench_return is not None else None
    window = [x for x in series if p.made_at <= x[0] <= as_of]
    mdd = max_drawdown([p.price_at_call] + [c for _, c in window]) if window else None

    def close(x):
        return {"value": x[1], "date": ymd(x[0])} if x is not None else None

    best = worst = None
    for x in window:
        if best is None or x[1] > best[1]:
            best = x
        if worst is None or x[1] < worst[1]:
            worst = x
    rb = p.review_by
    review_status = "none" if rb is None else "not-yet" if as_of < rb else "due" if total_days(as_of - rb) <= 30 else "overdue"

    counts = {v: 0 for v in RETRO_VERDICTS}
    claims = []
    for c in p.claims:
        target = c.target if c.target is not None else (rr if c.metric == "nroe" and not _is_judge(c) else None)
        by = c.by if c.by is not None else p.review_by
        if by is None and not _is_judge(c):
            notes.append("%s %s: no by and no reviewBy - the claim can never be REJECTED; record reviewBy" % (p.id, c.id))
        if _is_judge(c):
            v = RetroVerdict("JUDGE", None, None, "no mechanical metric: judge with cited evidence")
        elif c.metric in RETRO_PRICE_METRICS:
            v = _retro_price_claim(p, c.metric, c.op, target, c.test, by, as_of, series, bench)
        else:
            v = _retro_fundamentals_claim(p, c.metric, c.op, target, by, as_of, fund_dir, amend, funds, notes)
        if c.target is None and target is not None:
            v = v._replace(note="target defaulted to rr %s; %s" % (f_num(target), v.note))
        counts[v.name] += 1
        claims.append({
            "id": c.id, "text": c.text, "metric": c.metric, "op": c.op, "target": target,
            "by": None if by is None else ymd(by), "test": c.test, "verdict": v.name,
            "evidence": {"value": v.value, "date": None if v.date is None else ymd(v.date), "note": v.note},
        })
    o = {
        "id": p.id, "ticker": p.ticker, "action": p.action, "kind": p.kind, "file": p.file,
        "madeAt": ymd(p.made_at), "reviewBy": None if rb is None else ymd(rb), "reviewStatus": review_status,
        "daysElapsed": int(total_days(as_of - p.made_at)),
        "priceAtCall": p.price_at_call, "priceNow": None if now is None else now[1], "priceNowDate": None if now is None else ymd(now[0]),
        "totalReturn": R(total_return),
        "benchmark": p.benchmark, "benchmarkAtCall": p.benchmark_at_call, "benchmarkNow": None if bench_now is None else bench_now[1],
        "benchmarkReturn": R(bench_return), "excessReturn": R(excess),
        "maxDrawdown": R(mdd), "bestClose": close(best), "worstClose": close(worst),
        "claims": claims,
        "summary": {v.lower(): counts[v] for v in RETRO_VERDICTS},
    }
    return o, counts


def _retro_met(v, op, target):
    if op == "ge":
        return v >= target
    if op == "gt":
        return v > target
    if op == "le":
        return v <= target
    if op == "lt":
        return v < target
    return abs(v - target) <= 1e-9 * max(1.0, abs(target))


def _retro_price_claim(p, metric, op, target, test, by, as_of, series, bench):
    """Price and returns over [madeAt, min(by, asOf)]. touch: met at any close (the first such close is the evidence).
    at: the value at the last close on or before by, decided only once by has passed."""
    if not series:
        return RetroVerdict("INCONCLUSIVE", None, None, "no dated bars for %s" % p.ticker)
    if metric == "excessReturn" and not bench:
        return RetroVerdict("INCONCLUSIVE", None, None, "no benchmark and benchmarkAtCall in the prediction"
                            if p.benchmark is None or p.benchmark_at_call is None else "no dated bars for benchmark %s" % p.benchmark)
    passed = by is not None and by < as_of
    end = by if passed else as_of

    def value(t, c):
        if metric == "price":
            return c
        if metric == "totalReturn":
            return c / p.price_at_call - 1
        bc = _retro_at(bench, t)
        return (c / p.price_at_call - 1) - (bc[1] / p.benchmark_at_call - 1) if bc is not None else None

    def shown(v):
        return v if metric == "price" else R(v)

    if test == "at":
        x = _retro_at(series, end)
        if x is None or x[0] < p.made_at:
            if passed:
                return RetroVerdict("INCONCLUSIVE", None, None, "no bars for %s between madeAt and %s" % (p.ticker, ymd(by)))
            return RetroVerdict("PENDING", None, None, "at-deadline test: no close since madeAt yet")
        v = value(*x)
        if v is None:
            return RetroVerdict("INCONCLUSIVE", None, None, "no %s close on or before %s" % (p.benchmark, ymd(x[0])))
        if not passed:
            return RetroVerdict("PENDING", shown(v), x[0], "at-deadline test: latest close; decided at the last close on or before %s" % ymd(by)
                                if by is not None else "at-deadline test with no by and no reviewBy: stays PENDING")
        return _retro_stale(shown(v), x[0], by) or RetroVerdict("SUPPORTED" if _retro_met(v, op, target) else "REJECTED", shown(v), x[0],
                                                                "at-deadline test: value at the last close on or before %s" % ymd(by))

    last_seen = None
    for t, c in series:
        if t < p.made_at or t > end:
            continue
        v = value(t, c)
        if v is None:
            continue
        if _retro_met(v, op, target):
            return RetroVerdict("SUPPORTED", shown(v), t, "touch test: first close meeting %s %s %s" % (metric, op, f_num(target)))
        last_seen = (shown(v), t)
    if passed:
        if last_seen is not None:
            return _retro_stale(last_seen[0], last_seen[1], by) or RetroVerdict(
                "REJECTED", last_seen[0], last_seen[1], "touch test: never met by %s; value at the last close on or before it" % ymd(by))
        return RetroVerdict("INCONCLUSIVE", None, None, "no bars for %s between madeAt and %s" % (p.ticker, ymd(by)))
    return RetroVerdict("PENDING", None if last_seen is None else last_seen[0], None if last_seen is None else last_seen[1], "touch test: not met yet; latest close")


def _retro_stale(value, t, decided):
    """INCONCLUSIVE when the close that would decide a claim is too old for the decision date (bars that end early)."""
    if (decided.date() - t.date()).days > RETRO_MAX_STALE_DAYS:
        return RetroVerdict("INCONCLUSIVE", value, t, "latest close %s is more than %d days before %s: bars too old to decide"
                            % (ymd(t), RETRO_MAX_STALE_DAYS, ymd(decided)))
    return None


def _retro_fundamentals_claim(p, metric, op, target, by, as_of, fund_dir, amend, funds, notes):
    """Fundamentals field or nroe: the latest fiscal year ending after madeAt (and by `by`) in --fundamentals/<T>.fundamentals.json.
    Point in time by fiscal-year end (not filing date), so the touch/at test does not apply."""
    if fund_dir is None:
        return RetroVerdict("INCONCLUSIVE", None, None, "no --fundamentals directory given")
    fe = funds.get(p.ticker)
    if fe is None:
        path = os.path.join(fund_dir, "%s.fundamentals.json" % p.ticker)
        if not os.path.isfile(path):
            fe = (None, path, "%s not found" % path)
        else:
            try:
                f = Fundamentals.load(path)
                off, arg = amend
                ap = None if off else amendments_path_for(path, f.ticker, arg)
                if ap is not None:
                    doc = load_amendments(ap)
                    if arg is None or os.path.isdir(arg) or amendments_for(doc, f):
                        apply_amendments(f, doc)
                if f.amendments:
                    notes.append("%s: %s" % (path, amendments_warning(f)))
                fe = (f, path, None)
            except UsageError:
                raise
            except Refusal as ex:
                fe = (None, path, str(ex))
            except Exception as ex:  # noqa: BLE001 - mirrors `catch (Exception ex) when (ex is not UsageException)`
                fe = (None, path, "%s: %s" % (path, describe(ex)))
        funds[p.ticker] = fe
    fd, path, error = fe
    if fd is None:
        return RetroVerdict("INCONCLUSIVE", None, None, error)
    passed = by is not None and by < as_of
    idx = -1
    for i, y in enumerate(fd.years):
        if y.end is not None and y.end > p.made_at and (by is None or y.end <= by):
            idx = i
    if idx < 0:
        if passed:
            return RetroVerdict("INCONCLUSIVE", None, None, "no fiscal year ending after %s and by %s in %s" % (ymd(p.made_at), ymd(by), path))
        return RetroVerdict("PENDING", None, None, "no fiscal year ending after %s in %s yet" % (ymd(p.made_at), path))
    yr = fd.years[idx]
    raw = per_year(fd, True)[idx].nroe if metric == "nroe" else yr[metric]
    value = R(raw) if metric == "nroe" else raw
    if value is None:
        return RetroVerdict("INCONCLUSIVE", None, yr.end, "%s not available for FY%s in %s" % (metric, yr.fy, path))
    src = "FY%s in %s" % (yr.fy, path)
    if _retro_met(raw, op, target):
        return RetroVerdict("SUPPORTED", value, yr.end, src)
    if passed:
        return RetroVerdict("REJECTED", value, yr.end, src)
    return RetroVerdict("PENDING", value, yr.end, src + "; not met yet, a later fiscal year before the deadline may change it")


def _retro_dated(bars, symbol):
    s = bars.get(symbol)
    return [x for x in s if x[0].year > 1900] if s is not None else []


def _retro_at(s, d):
    r = None
    for x in s:
        if x[0] > d:
            break
        r = x
    return r


def _retro_load(path):
    try:
        o = parse_json(read_all_text(path))
    except DotNetError as ex:
        if ex.type_name != "JsonReaderException":
            raise
        raise UsageError("%s: invalid JSON (%s)" % (path, ex)) from None
    if not isinstance(o, dict):
        raise UsageError("%s: expected a prediction object (see shared/templates/prediction.example.json)" % path)

    def opt_(x, k):
        v = node_str(x.get(k))
        v = None if v is None else v.strip()
        return v or None

    def req(x, where, k):
        v = opt_(x, k)
        if v is None:
            raise UsageError('%s: "%s" is required' % (where, k))
        return v

    def day(where, k, v):
        d = try_parse_date(v, utc=True)
        if d is None:
            raise UsageError("%s: \"%s\" '%s' is not a date (use yyyy-MM-dd)" % (where, k, v))
        return d.replace(hour=0, minute=0, second=0, microsecond=0)

    def positive(k):
        if o.get(k) is None:
            return None
        v = j_num(o[k])
        if v is not None and finite(v) and v > 0:
            return v
        raise UsageError('%s: "%s" must be a positive number' % (path, k))

    pid = req(o, path, "id")
    ticker = upper_inv(req(o, path, "ticker"))
    made_at = day(path, "madeAt", req(o, path, "madeAt"))
    price_at_call = positive("priceAtCall")
    if price_at_call is None:
        raise UsageError('%s: "priceAtCall" is required' % path)
    rbs = opt_(o, "reviewBy")
    review_by = day(path, "reviewBy", rbs) if rbs is not None else None
    arr = o.get("claims")
    if not isinstance(arr, list):
        raise UsageError('%s: "claims" must be an array' % path)
    claims = []
    for i, c in enumerate(arr):
        where = "%s: claims[%d]" % (path, i)
        if not isinstance(c, dict):
            raise UsageError("%s must be an object" % where)
        cid = req(c, where, "id")
        where = "%s: claims[%d] (%s)" % (path, i, cid)
        text = req(c, where, "text")
        metric = opt_(c, "metric")
        bys = opt_(c, "by")
        by = day(where, "by", bys) if bys is not None else None
        if metric is None or metric == "text":
            claims.append(RetroClaim(cid, text, metric, None, None, by, None))
            continue
        if metric not in RETRO_PRICE_METRICS and metric != "nroe" and metric not in K.ALL:
            raise UsageError("%s: \"metric\" '%s' is not price, totalReturn, excessReturn, nroe, a fundamentals field or text" % (where, metric))
        op = opt_(c, "op")
        if op is None or op not in RETRO_OPS:
            raise UsageError('%s: "op" must be ge, gt, le, lt or eq' % where)
        target = None
        if c.get("target") is not None:
            target = j_num(c["target"])
            if target is None:
                raise UsageError("%s: \"target\" '%s' is not a number" % (where, node_str(c["target"])))
        if target is None and metric != "nroe":
            raise UsageError('%s: "target" is required for metric %s' % (where, metric))
        test = opt_(c, "test")
        if test is not None and test not in RETRO_TESTS:
            raise UsageError('%s: "test" must be touch or at' % where)
        if metric in RETRO_PRICE_METRICS:
            test = test or _retro_default_test(metric, op)
        elif test is not None:
            raise UsageError('%s: "test" applies to price, totalReturn and excessReturn only (fundamentals claims use the fiscal year by the deadline)' % where)
        claims.append(RetroClaim(cid, text, metric, op, target, by, test))
    bm = opt_(o, "benchmark")
    return RetroPrediction(path, pid, ticker, opt_(o, "action"), opt_(o, "kind"), made_at, review_by, price_at_call,
                           None if bm is None else upper_inv(bm), positive("benchmarkAtCall"), claims)


# =============================================================================================
# portfolio: diversification audit + band rebalancing proposal
# =============================================================================================

# spec: a holding in the speculation sleeve ("sleeve": "speculative"): an out-of-method name held on a thesis, not on a
# StockVal rating. It is capped by the sleeve rules instead of taking part in targetN, tilts and the SELL-rated limit.
Holding = namedtuple("Holding", "symbol qty mv cost_basis sector industry rating score spec")


def _cost(h):
    """At-cost caps fall back to market value (with a warning) when the cost is unknown."""
    return h.mv if h.cost_basis is None else h.cost_basis


def cmd_portfolio(a):
    if not a.positional:
        raise UsageError("portfolio: portfolio.json required")
    doc = parse_json(read_all_text(a.positional[0]))
    if doc is None:
        raise null_ref()
    bars = read_bars(*[parse_json(read_all_text(p)) for p in a.all("bars")])
    out_write(portfolio_compute(doc, bars))


def _upper_sym(node):
    s = j_str(node)
    if s is None:
        raise null_ref()
    return upper_inv(s)


def portfolio_compute(doc, bars):
    st = jget(doc, "settings")

    def setting(k, default):
        return coalesce(j_num(jget(st, k)), default)

    target_n = coalesce(j_int(jget(st, "targetN")), 50)
    cap_mult, band, sector_cap = setting("capMultiple", 2.0), setting("band", 0.20), setting("sectorCap", 0.25)
    industry_cap, max_corr = setting("industryCap", 0.15), setting("maxAvgCorrelation", 0.5)
    sell_max, rf = setting("sellRatedMax", 0.10), setting("riskFreeRate", 0.04)
    cash_reserve, min_trade = setting("cashReservePct", 0.0), setting("minTradeNotional", 25.0)
    spec_cap, spec_name_cap, spec_ceiling = setting("speculationCap", 0.05), setting("speculationNameCap", 0.01), setting("speculationCeiling", 0.10)
    min_sectors = coalesce(j_int(jget(st, "minSectors")), 8)
    tilt = coalesce(j_bool(jget(st, "tiltByScore"), "tiltByScore"), False)
    benchmark = coalesce(j_str(jget(st, "benchmark")), "SPY")
    account = lower_inv(coalesce(j_str(jget(doc, "accountType")), "taxable"))
    ao = j_str(jget(doc, "asOf"))
    as_of = utc_date(ao) if ao is not None else _utcnow().replace(hour=0, minute=0, second=0, microsecond=0)
    input_warnings = []
    cash = coalesce(j_num(jget(doc, "cash")), 0.0)
    if j_num(jget(doc, "cash")) is None:
        input_warnings.append("cash not supplied: assumed 0")

    holdings = []
    for h in as_array(jget(doc, "holdings")) or []:
        if h is None:
            continue
        sym = _upper_sym(jget(h, "symbol"))
        qty = coalesce(j_num(jget(h, "qty")), 0.0)
        mv_in = j_num(coalesce(jget(h, "marketValue"), jget(h, "market_value")))
        px_in = j_num(coalesce(jget(h, "currentPrice"), jget(h, "current_price")))
        if mv_in is None and (px_in is None or j_num(jget(h, "qty")) is None):
            raise Refusal("holding %s: no marketValue and no qty x currentPrice - cannot size it; refresh positions (Alpaca get_all_positions)" % sym)
        mv = mv_in if mv_in is not None else qty * px_in
        rating = j_str(jget(h, "rating"))
        rating = upper_inv(rating.strip()) if rating is not None else None
        if rating is not None and rating not in ("BUY", "HOLD", "SELL"):
            input_warnings.append("holding %s: rating '%s' is not BUY/HOLD/SELL - treated as unrated (REDUCE from the community band is not a SELL)" % (sym, rating))
            rating = None
        sleeve = j_str(jget(h, "sleeve"))
        sleeve = lower_inv(sleeve.strip()) if sleeve is not None else None
        is_spec = sleeve == "speculative"
        if sleeve not in (None, "", "core", "speculative"):
            input_warnings.append("holding %s: sleeve '%s' is not 'speculative' - treated as a core holding" % (sym, sleeve))
        cost = j_num(coalesce(jget(h, "costBasis"), jget(h, "cost_basis")))
        score = j_num(jget(h, "score"))
        if is_spec and (rating is not None or score is not None):
            input_warnings.append("holding %s: rating and score are ignored for a SPECULATIVE sleeve holding (it is outside StockVal's scope)" % sym)
            rating, score = None, None
        if is_spec and cost is None:
            input_warnings.append("holding %s: costBasis missing - the sleeve's at-cost caps use its market value instead" % sym)
        holdings.append(Holding(sym, qty, mv, cost, coalesce(j_str(jget(h, "sector")), "Unknown"), coalesce(j_str(jget(h, "industry")), "Unknown"),
                                rating, score, is_spec))
    if not holdings:
        raise Refusal("no holdings")
    invested = total(h.mv for h in holdings)
    total_value = invested + cash
    w = unique_dict((h.symbol, div(h.mv, invested)) for h in holdings)

    # --- Concentration
    hhi = total(x * x for x in w.values())
    neff = div(1, hhi)
    target = 1.0 / max(target_n, 1)
    cap = cap_mult * target

    def group_weights(key):
        g = {}
        for h in holdings:
            g[key(h)] = g.get(key(h), 0.0) + w[h.symbol]
        return g

    sectors, industries = group_weights(lambda h: h.sector), group_weights(lambda h: h.industry)
    sell_weight = total(w[h.symbol] for h in holdings if h.rating == "SELL")
    scored_h = [h for h in holdings if h.score is not None]
    w_score = div(total(w[h.symbol] * h.score for h in scored_h), total(w[h.symbol] for h in scored_h)) if scored_h else None

    # --- Risk model (weekly returns on dates common to all covered symbols)
    warnings = list(input_warnings)
    covered = [h.symbol for h in holdings if h.symbol in bars and len(bars[h.symbol]) >= 27
               and total_days(bars[h.symbol][-1][0] - bars[h.symbol][0][0]) >= 330]
    for h in holdings:
        if h.symbol not in covered:
            warnings.append("%s: less than ~1 year of bars - excluded from risk model" % h.symbol)
    risk = {}
    rc_rows = []
    avg_corr = dr = None
    if len(covered) >= 2:
        common = set(t for t, _ in bars[covered[0]])
        for s in covered[1:]:
            common &= set(t for t, _ in bars[s])
        dates = sorted(common)
        gaps = [total_days(b - a) for a, b in zip(dates, dates[1:])]
        ppy = cs_round(365.25 / median(gaps)) if gaps else 52.0
        if ppy >= 200:
            ppy = 252.0
        if len(dates) < 27:
            warnings.append("only %d common bar dates across holdings - risk model skipped (are all bar files the same timeframe and period?)" % len(dates))
        else:
            if len(dates) < 53:
                warnings.append("only %d common bar dates across holdings - risk statistics are noisy" % len(dates))
            idx = [[c for t, c in bars[s] if t in common] for s in covered]  # bars are already date-ordered
            T, N = len(dates) - 1, len(covered)
            Rm = [[div(idx[j][t + 1], idx[j][t]) - 1 for j in range(N)] for t in range(T)]
            S, corr, shrink = ledoit_wolf(Rm)
            ws = total(w[s] for s in covered)
            wc = [div(w[s], ws) for s in covered]
            Sw = [0.0] * N
            for i in range(N):
                for j in range(N):
                    Sw[i] += S[i][j] * wc[j]
            var_p = 0.0
            for i in range(N):
                var_p += wc[i] * Sw[i]
            sig_p = sqrt_(var_p)
            sum_w_sig = 0.0
            for i in range(N):
                sum_w_sig += wc[i] * sqrt_(S[i][i])
            # Diversification ratio: weighted average volatility over portfolio volatility.
            dr = div(sum_w_sig, sig_p)
            cs, cn = 0.0, 0
            for i in range(N):
                for j in range(i + 1, N):
                    cs += corr[i][j]
                    cn += 1
            avg_corr = cs / cn
            for i in range(N):
                # Euler risk contribution: w_i (S w)_i / w'S w.
                pct = div(wc[i] * Sw[i], var_p)
                rc_rows.append({"symbol": covered[i], "weight": R(wc[i]), "riskContributionPct": R(pct), "ratio": R(div(pct, wc[i]), 2),
                                "annualVol": R(sqrt_(S[i][i] * ppy)), "flag": pct > 2 * wc[i]})

            # Historical series of current weights.
            pr = [0.0] * T
            for t in range(T):
                for j in range(N):
                    pr[t] += wc[j] * Rm[t][j]
            nav = [1.0]
            for r in pr:
                nav.append(nav[-1] * (1 + r))
            ann_ret, ann_vol = pow_(nav[-1], ppy / T) - 1, stdev(pr) * math.sqrt(ppy)
            downside = [r for r in pr if r < 0]
            ddev = sqrt_(total(r * r for r in downside) / len(pr)) * math.sqrt(ppy) if len(downside) > 1 else NAN
            risk["observations"] = T
            risk["barsPerYear"] = ppy
            risk["ledoitWolfShrinkage"] = R(shrink)
            risk["annualVolatilityModel"] = R(sig_p * math.sqrt(ppy))
            risk["annualVolatilityHistorical"] = R(ann_vol)
            risk["annualReturnHistorical"] = R(ann_ret)
            risk["maxDrawdown"] = R(max_drawdown(nav))
            risk["sharpe"] = R(div(ann_ret - rf, ann_vol), 2)
            risk["sortino"] = R(div(ann_ret - rf, ddev), 2)
            risk["coverageWeight"] = R(ws)
            bb = bars.get(benchmark)
            if bb is not None:
                bmap = dict(bb)
                if all(d in bmap for d in dates):
                    br = [div(bmap[dates[t + 1]], bmap[dates[t]]) - 1 for t in range(T)]
                    mb, mp, cov, vb = mean_of(br), mean_of(pr), 0.0, 0.0
                    for t in range(T):
                        cov += (pr[t] - mp) * (br[t] - mb)
                        vb += (br[t] - mb) * (br[t] - mb)
                    risk["beta"] = R(div(cov, vb), 2)
                    risk["trackingError"] = R(stdev([p - b for p, b in zip(pr, br)]) * math.sqrt(ppy))
                    risk["benchmark"] = benchmark
                else:
                    warnings.append("benchmark %s bars do not cover all portfolio dates - beta omitted" % benchmark)
            else:
                warnings.append("no bars for benchmark %s - beta/tracking error omitted" % benchmark)
    else:
        warnings.append("risk model needs weekly bars for at least 2 holdings")

    # --- Scorecard
    checks = []

    def check(rule, value, threshold, status, detail=None):
        checks.append({"rule": rule, "value": R(value), "threshold": threshold, "status": status, "detail": detail})

    # Sleeve holdings are capped by the sleeve rules below, so the count, cap and floor checks cover core holdings only.
    core = [h for h in holdings if not h.spec]
    spec = [h for h in holdings if h.spec]
    n = len(core)
    check("holdings count", float(n), ">= %d (extreme diversification); >= 30 minimum" % target_n, "pass" if n >= target_n else "warn" if n >= 30 else "fail")
    check("effective N (1/HHI)", neff, ">= 0.7 x N and >= 30", "pass" if neff >= 0.7 * n and neff >= 30 else "warn" if neff >= 20 else "fail")
    over_cap = ["%s %s" % (h.symbol, f_pct(w[h.symbol], 1)) for h in core if w[h.symbol] > cap]
    check("position cap", max(w[h.symbol] for h in core) if core else None, "<= %s (%sx target)" % (f_pct(cap, 1), f_num(cap_mult)), "pass" if not over_cap else "fail", ", ".join(over_cap) if over_cap else None)
    tiny = [h.symbol for h in core if w[h.symbol] < 0.5 * target]
    check("position floor", min(w[h.symbol] for h in core) if core else None, ">= %s (0.5x target)" % f_pct(0.5 * target, 2), "pass" if not tiny else "warn", ", ".join(tiny) if tiny else None)
    known_sectors = [k for k in sectors if k != "Unknown"]
    check("sector count", float(len(known_sectors)), ">= %d of 11 GICS sectors" % min_sectors, "pass" if len(known_sectors) >= min_sectors else "fail")
    big_sectors = ["%s %s" % (k, f_pct(v, 0)) for k, v in sectors.items() if v > sector_cap]
    check("sector cap", max(sectors.values()), "<= %s" % f_pct(sector_cap, 0), "pass" if not big_sectors else "fail", ", ".join(big_sectors) if big_sectors else None)
    big_ind = ["%s %s" % (k, f_pct(v, 0)) for k, v in industries.items() if v > industry_cap and k != "Unknown"]
    known_ind = [v for k, v in industries.items() if k != "Unknown"]
    check("industry cap", max(known_ind) if known_ind else 0.0, "<= %s" % f_pct(industry_cap, 0), "pass" if not big_ind else "fail", ", ".join(big_ind) if big_ind else None)
    if "Unknown" in sectors:
        warnings.append("some holdings have no sector: sector/industry checks are incomplete")
    if avg_corr is not None:
        check("average pairwise correlation", avg_corr, "<= %s" % f_num(max_corr), "pass" if avg_corr <= max_corr else "fail")
    if dr is not None:
        check("diversification ratio", dr, ">= 1.4 (higher is better)", "pass" if dr >= 1.4 else "warn" if dr >= 1.2 else "fail")
    rc_flags = sum(1 for r in rc_rows if r["flag"])
    if rc_rows:
        check("risk contribution", float(rc_flags), "no name > 2x its weight share", "pass" if rc_flags == 0 else "warn")
    check("weight in SELL-rated names", sell_weight, "<= %s" % f_pct(sell_max, 0), "pass" if sell_weight <= sell_max else "fail")

    # --- Speculation sleeve: capped at cost on the way in (whole sleeve and per name), and by a ceiling at market value.
    # Percentages are of the whole portfolio (holdings plus cash).
    spec_mv, spec_cost = total(h.mv for h in spec), total(_cost(h) for h in spec)
    spec_cost_pct, spec_mv_pct = div(spec_cost, total_value), div(spec_mv, total_value)
    spec_breaches = []
    if spec_cost_pct > spec_cap:
        spec_breaches.append("sleeve cost is %s of the portfolio, above the %s cap at cost: no new sleeve buys" % (f_pct(spec_cost_pct, 2), f_pct(spec_cap, 1)))
    over_name = [h for h in spec if div(_cost(h), total_value) > spec_name_cap]
    for h in over_name:
        spec_breaches.append("%s: cost is %s of the portfolio, above the %s per-name cap at cost: do not add to it"
                             % (h.symbol, f_pct(div(_cost(h), total_value), 2), f_pct(spec_name_cap, 1)))
    if spec_mv_pct > spec_ceiling:
        spec_breaches.append("sleeve market value is %s of the portfolio, above the %s ceiling: trims proposed" % (f_pct(spec_mv_pct, 2), f_pct(spec_ceiling, 1)))
    spec_capacity = cmax(0, cmin(spec_cap * total_value - spec_cost, spec_ceiling * total_value - spec_mv))
    if spec:
        check("speculation sleeve at cost", spec_cost_pct, "<= %s of the portfolio at cost" % f_pct(spec_cap, 1), "pass" if spec_cost_pct <= spec_cap else "fail")
        check("speculation name cap at cost", max(div(_cost(h), total_value) for h in spec), "<= %s of the portfolio per name at cost" % f_pct(spec_name_cap, 1),
              "pass" if not over_name else "fail", ", ".join(h.symbol for h in over_name) if over_name else None)
        check("speculation ceiling at market", spec_mv_pct, "<= %s of the portfolio at market value" % f_pct(spec_ceiling, 1), "pass" if spec_mv_pct <= spec_ceiling else "fail")
    unrated = [h.symbol for h in core if h.rating is None]
    if unrated:
        warnings.append("%d holdings have no company-value-evaluator rating: %s%s" % (len(unrated), ", ".join(unrated[:15]), ", ..." if len(unrated) > 15 else ""))

    # --- Rebalancing proposal: equal (or score-tilted) targets with a tolerance band; trade only band breaches.
    intents = []  # (holding, side, amount, reason)
    keep = [h for h in core if h.rating != "SELL"]
    investable = total_value * (1 - cash_reserve)
    tgt = {}
    if keep:
        if tilt:
            unscored = [h.symbol for h in keep if h.score is None]
            if unscored:
                warnings.append("tiltByScore: %d unscored holdings treated as score 50: %s" % (len(unscored), ", ".join(unscored[:10])))
            mult = {h.symbol: clamp(0.5 + coalesce(h.score, 50.0) / 100 * 1.5, 0.5, 2.0) for h in keep}
            sm = total(mult.values())
            for h in keep:
                tgt[h.symbol] = mult[h.symbol] / sm
        else:
            for h in keep:
                tgt[h.symbol] = 1.0 / len(keep)
    if keep and 1.0 / len(keep) > cap:
        warnings.append("with %d names equal weight is %s, above the %s cap - add names (run value-candidate-screener) rather than forcing sales to cash"
                        % (len(keep), f_pct(1.0 / len(keep), 1), f_pct(cap, 1)))

    def dated_entries(key):
        entries = []
        node = jget(doc, key)
        for x in node if isinstance(node, list) else []:
            if x is None:
                raise null_ref()
            ds = j_str(jget(x, "date"))
            if ds is None:
                raise null_ref()
            entries.append((_upper_sym(jget(x, "symbol")), utc_date(ds)))
        return entries

    loss_sales, recent_buys = dated_entries("lossSales"), dated_entries("recentBuys")
    cash_avail = cash - total_value * cash_reserve
    h_by = unique_dict((h.symbol, h) for h in holdings)

    # Wash-sale window (IRS): a loss sale is disallowed if the same security is bought within 30 days before or after it.
    # Selling at a loss today: purchases in the 30 days up to as_of are a risk (later purchases are covered by the
    # "do not repurchase for 31 days" note). Buying today: loss sales in the 30 days up to as_of are a risk.
    # Entries dated after as_of have not happened yet and are ignored.
    def in_last_30_days(d):
        return 0 <= total_days(as_of - d) <= 30

    def trade(h, side, notional, reason):
        price = div(h.mv, h.qty) if h.qty != 0 else None
        full_exit = side == "sell" and notional >= h.mv - 0.01
        t = {
            "symbol": h.symbol, "side": side, "notional": cs_round(notional, 2),
            "approxQty": h.qty if full_exit else floor_(notional / price * 1000) / 1000 if is_pos(price) else None,
            "fullExit": full_exit, "reason": reason,
        }
        if h.spec:
            t["sleeve"] = "speculative"
        notes = []
        if side == "sell" and h.cost_basis is not None and h.mv > 0:
            gain_on_sale = (h.mv - h.cost_basis) * notional / h.mv
            t["estRealizedGain"] = cs_round(gain_on_sale, 2)
            if account == "taxable" and gain_on_sale > 0:
                notes.append("realizes a gain: in a taxable account prefer high-basis / long-term lots, or widen the band for this name")
            if gain_on_sale < 0 and any(sym == h.symbol and in_last_30_days(d) for sym, d in recent_buys):
                notes.append("WASH SALE RISK: loss sale within 30 days of a purchase of the same security - loss may be disallowed")
            if gain_on_sale < 0:
                notes.append("loss sale: do not repurchase (any account, incl. IRA) for 31 days")
        if side == "buy":
            ls = next((d for sym, d in loss_sales if sym == h.symbol and in_last_30_days(d)), None)
            if ls is not None:
                until = ymd(ls + _dt.timedelta(days=31))
                notes.append("WASH SALE RISK: sold at a loss on %s; defer buy until %s" % (ymd(ls), until))
                t["deferUntil"] = until
        t["taxNotes"] = notes
        return t

    for h in holdings:
        if h.rating == "SELL":
            intents.append((h, "sell", h.mv, "rated SELL by company-value-evaluator"))
            cash_avail += h.mv

    # Sleeve above its ceiling at market value: trim to the ceiling, largest overweight first (overweight = market value
    # above an equal share of the ceiling). Sleeve names are never bought here - a fall in price is not a reason to add.
    spec_trimmed = 0.0
    if spec_mv > spec_ceiling * total_value:
        share = spec_ceiling * total_value / len(spec)
        left = spec_mv - spec_ceiling * total_value
        for h in sorted(spec, key=lambda x: x.mv - share, reverse=True):
            amt = cmin(left, cmax(0, h.mv - share))
            if amt < min_trade:
                if amt > 0:
                    warnings.append("sleeve trim of %s (%s) is below minTradeNotional - not proposed" % (h.symbol, f_fixed(amt, 2)))
                continue
            intents.append((h, "sell", amt, "SPECULATIVE sleeve is %s of the portfolio at market value, above the %s ceiling; trim to the ceiling, largest overweight first"
                            % (f_pct(spec_mv_pct, 2), f_pct(spec_ceiling, 1))))
            cash_avail += amt
            left -= amt
            spec_trimmed += amt
    # Core names are sized against what is investable outside the sleeve.
    core_investable = investable - (spec_mv - spec_trimmed)

    buys = []
    for h in keep:
        cw, tw = div(h.mv, core_investable), tgt[h.symbol]
        lo, hi = tw * (1 - band), cmin(tw * (1 + band), cmax(cap, tw))
        if cw > hi:
            amt = (cw - hi) * core_investable
            if amt >= min_trade:
                intents.append((h, "sell", amt, "weight %s above band edge %s (target %s); trim to edge" % (f_pct(cw, 2), f_pct(hi, 2), f_pct(tw, 2))))
                cash_avail += amt
        elif cw < lo:
            buys.append((h, (lo - cw) * core_investable, "weight %s below band edge %s (target %s); add to edge" % (f_pct(cw, 2), f_pct(lo, 2), f_pct(tw, 2))))
    # Fund band breaches first (most underweight first), then route leftover cash to remaining underweights toward target.
    for h, want, reason in sorted(buys, key=lambda b: div(div(b[1], core_investable), tgt[b[0].symbol]), reverse=True):
        amt = cmin(want, cmax(0, cash_avail))
        if amt < min_trade:
            warnings.append("insufficient cash to restore %s to its band" % h.symbol)
            continue
        intents.append((h, "buy", amt, reason + (" (partially funded)" if amt < want - 0.01 else "")))
        cash_avail -= amt
    if cash_avail >= min_trade:
        post = {h.symbol: h.mv for h in holdings}
        for h, side, amt, _ in intents:
            post[h.symbol] += (1 if side == "buy" else -1) * amt
        gaps = [(h, tgt[h.symbol] * core_investable - post[h.symbol]) for h in keep]
        gaps = [(h, g) for h, g in gaps if g > min_trade]
        total_gap = total(g for _, g in gaps)
        for h, g in gaps:
            amt = cmin(g, div(cash_avail * g, total_gap))
            if amt >= min_trade:
                intents.append((h, "buy", amt, "cash routed to underweight (toward target)"))

    # One ticket per symbol and side.
    grouped = {}
    for h, side, amt, reason in intents:
        grouped.setdefault((h.symbol, side), []).append((h, amt, reason))
    trades = [trade(g[0][0], side, total(x[1] for x in g), "; ".join(x[2] for x in g)) for (_, side), g in grouped.items()]
    trades.sort(key=lambda t: (0 if t["side"] == "sell" else 1, -t["notional"]))

    # Net per symbol for the after-state.
    after = {h.symbol: h.mv for h in holdings}
    for t in trades:
        after[t["symbol"]] += (1 if t["side"] == "buy" else -1) * t["notional"]
    after_inv = total(v for v in after.values() if v > 0.01)
    aw = {k: v / after_inv for k, v in after.items() if v > 0.01}
    a_hhi = total(x * x for x in aw.values()) if aw else None
    a_sect = {}
    for k, v in aw.items():
        a_sect[h_by[k].sector] = a_sect.get(h_by[k].sector, 0.0) + v

    by_weight = sorted(w.items(), key=lambda kv: kv[1], reverse=True)
    return {
        "asOf": ymd(as_of), "accountType": account,
        "totals": {"invested": cs_round(invested, 2), "cash": cs_round(cash, 2), "cashPct": R(div(cash, total_value))},
        "settings": {"targetN": target_n, "targetWeight": R(target), "cap": R(cap), "band": band, "sectorCap": sector_cap,
                     "industryCap": industry_cap, "minSectors": min_sectors, "tiltByScore": tilt},
        "concentration": {
            "holdings": len(holdings), "hhi": R(hhi), "effectiveN": R(neff, 1),
            "topWeights": [{"symbol": k, "weight": R(v)} for k, v in by_weight[:10]],
            "sectors": {k: R(v) for k, v in sorted(sectors.items(), key=lambda kv: kv[1], reverse=True)},
            "industries": {k: R(v) for k, v in sorted(industries.items(), key=lambda kv: kv[1], reverse=True)[:15]},
        },
        "risk": risk,
        "correlation": {"averagePairwise": R(avg_corr), "diversificationRatio": R(dr, 2)},
        "riskContributions": sorted(rc_rows, key=lambda r: coalesce(r["riskContributionPct"], -INF), reverse=True),
        "valueOverlay": {"weightedScore": R(w_score, 1), "weightInSellRated": R(sell_weight), "unrated": len(unrated)},
        "speculation": {
            "label": "SPECULATIVE", "holdings": len(spec), "cost": cs_round(spec_cost, 2), "marketValue": cs_round(spec_mv, 2),
            "costPct": R(spec_cost_pct), "marketPct": R(spec_mv_pct),
            "caps": {"speculationCap": spec_cap, "speculationNameCap": spec_name_cap, "speculationCeiling": spec_ceiling},
            "capacityAtCost": cs_round(spec_capacity, 2), "maxNewNameAtCost": cs_round(cmin(spec_capacity, spec_name_cap * total_value), 2),
            "names": [{
                "symbol": h.symbol, "label": "SPECULATIVE", "cost": cs_round(_cost(h), 2), "costBasisKnown": h.cost_basis is not None,
                "marketValue": cs_round(h.mv, 2), "costPct": R(div(_cost(h), total_value)), "marketPct": R(div(h.mv, total_value)),
            } for h in spec],
            "breaches": spec_breaches,
            "rules": "Sleeve names are sized by the caps, not by targetN, tilts or ratings. New buys must fit capacityAtCost and maxNewNameAtCost. "
                     "They are never bought on a band breach or a price fall, and are trimmed only above the ceiling.",
        },
        "scorecard": checks,
        "proposedTrades": trades,
        "after": {
            "holdings": len(aw), "hhi": R(a_hhi), "effectiveN": R(div(1, a_hhi) if a_hhi is not None else None, 1),
            "maxWeight": R(max(aw.values()) if aw else None),
            "maxSector": R(max(a_sect.values()) if a_sect else None), "cashAfter": cs_round(total_value - after_inv, 2),
        },
        "warnings": warnings,
        "status": "PROPOSAL - NOT EXECUTED",
        "disclaimer": "Educational output, not financial or tax advice. Trades are proposals for a paper account; nothing was executed.",
    }


def ledoit_wolf(X):
    """Ledoit & Wolf (2004) shrinkage of the sample covariance S toward mu*I (mu = average variance):
    C = delta*mu*I + (1-delta)*S with delta = min(b2, d2) / d2, where d2 = ||S - mu*I||^2 is the distance to the target
    and b2 = (1/T^2) sum_t ||z_t z_t' - S||^2 estimates the sampling error of S. Returns (C, sample corr, delta)."""
    T, N = len(X), len(X[0])
    mean = [0.0] * N
    for j in range(N):
        for t in range(T):
            mean[j] += X[t][j]
        mean[j] /= T
    Z = [[X[t][j] - mean[j] for j in range(N)] for t in range(T)]
    S = [[0.0] * N for _ in range(N)]
    for i in range(N):
        for j in range(i, N):
            s = 0.0
            for t in range(T):
                s += Z[t][i] * Z[t][j]
            S[i][j] = S[j][i] = s / T
    mu = 0.0
    for i in range(N):
        mu += S[i][i]
    mu /= N
    d2 = 0.0
    for i in range(N):
        for j in range(N):
            x = S[i][j] - (mu if i == j else 0)
            d2 += x * x
    b2 = 0.0
    for t in range(T):
        acc = 0.0
        for i in range(N):
            for j in range(N):
                x = Z[t][i] * Z[t][j] - S[i][j]
                acc += x * x
        b2 += acc
    b2 /= float(T) * T
    b2 = cmin(b2, d2)
    shrink = b2 / d2 if d2 > 0 else 1.0
    C = [[shrink * (mu if i == j else 0) + (1 - shrink) * S[i][j] for j in range(N)] for i in range(N)]
    corr = [[div(S[i][j], sqrt_(S[i][i] * S[j][j])) for j in range(N)] for i in range(N)]
    return C, corr, shrink


# =============================================================================================
# bars: optional direct Alpaca Market Data fetch, so large bar sets need not pass through the model's context.
# Same data as the Alpaca MCP get_stock_bars tool; read-only market data, never trading endpoints.
# =============================================================================================


def cmd_bars(a):
    if not a.positional:
        raise UsageError("bars: symbols required")
    key, secret = os.environ.get("APCA_API_KEY_ID"), os.environ.get("APCA_API_SECRET_KEY")
    if not key or not secret:
        raise Refusal("APCA_API_KEY_ID / APCA_API_SECRET_KEY not set: use the Alpaca MCP get_stock_bars tool and save its output instead")
    out_path = a.text("out")
    if out_path is None:
        raise UsageError("--out required")
    syms = []
    for p in a.positional:
        for s in p.split(","):
            s = upper_inv(s.strip())
            if s and s not in syms:
                syms.append(s)
    start = ymd(_utcnow() - _dt.timedelta(days=365.25 * coalesce(a.num("years"), 3.0)))
    tf, feed = a.text("timeframe") or "1Week", a.text("feed") or "iex"
    base_url = coalesce(os.environ.get("APCA_DATA_URL"), "https://data.alpaca.markets")
    headers = {"APCA-API-KEY-ID": key, "APCA-API-SECRET-KEY": secret, "User-Agent": "valuekit/" + VERSION}

    all_bars = {}
    requests = 0
    for c in range(0, len(syms), 50):
        chunk = syms[c:c + 50]
        token = None
        retries = 0
        while True:
            url = "%s/v2/stocks/bars?symbols=%s&timeframe=%s&start=%s&adjustment=all&feed=%s&limit=10000" % (
                base_url, urllib.parse.quote(",".join(chunk), safe=""), tf, start, feed)
            if token:
                url += "&page_token=" + urllib.parse.quote(token, safe="")
            status, body = http_get(url, headers, 100)
            requests += 1
            if status == 429 or status >= 500:
                retries += 1
                if retries > 5:
                    raise DotNetError("HttpRequestException", "Alpaca returned %d after 5 retries: %s" % (status, body_text(body)))
                retry_delay(3.0 * retries)
                token = coalesce(token, "")  # keep the loop alive for a first-page retry
                continue
            retries = 0
            if not 200 <= status < 300:  # bad keys, bad symbol, plan limits: an error, not a refusal for missing data
                raise DotNetError("HttpRequestException", "Alpaca returned %d: %s" % (status, body_text(body)))
            doc = parse_json(body_text(body))
            page = jget(doc, "bars")
            if page is not None and not isinstance(page, dict):
                raise DotNetError("InvalidOperationException", "The node must be of type 'JsonObject'.")
            for sym, arr in (page or {}).items():
                lst = all_bars.setdefault(sym, [])
                if arr is None:
                    raise null_ref()
                for b in as_array(arr):
                    if b is None or jget(b, "t") is None:
                        raise null_ref()
                    lst.append({"t": node_str(b["t"]), "c": j_num(b.get("c"))})
            token = get_string(jget(doc, "next_page_token"))
            time.sleep(0.35)  # stay under the free plan's 200 calls/minute
            if token is None:
                break
    write_all_text(out_path, dumps({"bars": all_bars}, indent=False, relaxed=False))
    missing = [s for s in syms if s not in all_bars]
    out_write({"status": "ok" if not missing else "partial", "file": out_path, "requests": requests, "symbols": len(all_bars), "missing": missing,
               "barsPerSymbol": {k: len(v) for k, v in all_bars.items()}})


# =============================================================================================
# Entry point
# =============================================================================================


def main(argv):
    sys.stdout.reconfigure(encoding="utf-8", newline="")  # JSON carries its own NL
    sys.stderr.reconfigure(encoding="utf-8")
    try:
        return run(argv)
    except Refusal as ex:
        if ex.scope is None:
            out_write({"status": "refused", "reason": str(ex)})
        else:
            out_write({"status": "refused", "scope": ex.scope, "reason": str(ex), "reasons": list(ex.reasons)})
        return 2
    except UsageError as ex:
        sys.stderr.write("%s\n%s\n" % (ex, USAGE))
        return 1
    except Exception as ex:  # noqa: BLE001 - every other failure is reported as JSON with exit 3
        out_write({"status": "error", "reason": reason_of(ex)})
        return 3


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
