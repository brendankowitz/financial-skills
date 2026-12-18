#!/usr/bin/env python3
"""Conformance tests for valuekit (both implementations).

Every case in cases.json runs one valuekit command against the fixtures in ./fixtures and checks:
  * the exit code;
  * hand-verified assertions ("checks"), e.g. StockVal $30.00 for the worked example;
  * the whole JSON output against a golden file in ./golden (numbers compared with a small tolerance).

The golden files are produced by the C# implementation (the reference). The Python port must reproduce them,
so the two cannot drift apart.

    python3 tests/valuekit/run_tests.py                 # Python implementation (default)
    python3 tests/valuekit/run_tests.py --impl cs       # C# via `dotnet run` (needs the .NET 10 SDK)
    python3 tests/valuekit/run_tests.py --impl both
    python3 tests/valuekit/run_tests.py --impl cs --update-golden   # regenerate goldens from C#
    python3 tests/valuekit/run_tests.py -k screen       # only cases whose name contains "screen"
    VALUEKIT_CMD="/path/to/valuekit" python3 tests/valuekit/run_tests.py   # any other build

Standard library only; Python 3.9+. No network: SEC, the data branch and Alpaca market data are served from fixtures
on localhost, optionally following a per-path script of statuses (secScript, dataScript, alpacaScript) so retries,
refusals and broken responses can be tested. See "about" in cases.json for the case keys.
"""
import argparse
import datetime
import fnmatch
import functools
import http.server
import json
import math
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.parse

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
SCRIPTS = os.path.join(ROOT, "plugins", "value-investing", "shared", "scripts")
FX = os.path.join(HERE, "fixtures")
GOLDEN = os.path.join(HERE, "golden")
REL_TOL, ABS_TOL = 1e-6, 1e-9


def impl_command(impl):
    if os.environ.get("VALUEKIT_CMD"):
        # Cases run with the temp dir as working directory: anchor relative paths that exist here.
        return [os.path.abspath(p) if not os.path.isabs(p) and os.path.exists(p) else p for p in shlex.split(os.environ["VALUEKIT_CMD"])]
    if impl == "py":
        return [sys.executable, os.path.join(SCRIPTS, "valuekit.py")]
    if impl == "cs":
        return ["dotnet", "run", os.path.join(SCRIPTS, "valuekit.cs"), "--"]
    raise ValueError(impl)


class _Handler(http.server.SimpleHTTPRequestHandler):
    """Serves the server's directory; a per-path script (self.server.script) can override the next responses.

    Script entries, consumed one per request to that path: an HTTP status (200 = serve the file as usual),
    "truncate" (200 with a Content-Length longer than the body, then close) or "badstatus" (a garbage status line)."""

    def log_message(self, *a):
        pass

    def do_GET(self):
        path = urllib.parse.urlsplit(self.path).path
        with self.server.lock:
            self.server.hits[path] = self.server.hits.get(path, 0) + 1
            seq = self.server.script.get(path)
            action = seq.pop(0) if seq else 200
        if action == 200:
            return super().do_GET()
        self.close_connection = True
        if action == "badstatus":
            self.wfile.write(b"garbage\r\n\r\n")
            return None
        if action == "truncate":
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", "1000")
            self.end_headers()
            self.wfile.write(b'{"ticker": "KO"')
            return None
        body = ('{"scripted": %d}' % action).encode()
        self.send_response(action)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
        return None


class Server:
    """Serves a directory on 127.0.0.1 for the duration of a case, optionally following a per-path script."""

    def __init__(self, directory, script=None):
        handler = functools.partial(_Handler, directory=directory)
        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.httpd.script = {k: list(v) for k, v in (script or {}).items()}
        self.httpd.hits = {}
        self.httpd.lock = threading.Lock()
        self.url = "http://127.0.0.1:%d" % self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *a):
        self.httpd.shutdown()
        self.httpd.server_close()


def build_data_branch(tmp, spec):
    """A fake `data` branch: fixture fundamentals with fetchedAt set relative to now.

    spec: {"tickers": [...], "ageDays": 1, "aliases": {"BRK-B": "KO"}, "raw": {"KO": "[]"}} - an alias serves the
    fixture of another ticker under the alias's file name and "ticker", raw serves the text as <name>.fundamentals.json;
    or {"dir": "rel"} to serve {tmp}/rel as it is (filled by `before` steps)."""
    if "dir" in spec:
        root = os.path.join(tmp, spec["dir"])
        os.makedirs(root, exist_ok=True)
        return root
    root = os.path.join(tmp, "databranch")
    os.makedirs(os.path.join(root, "fundamentals"), exist_ok=True)
    stamp = (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=spec.get("ageDays", 1))).strftime("%Y-%m-%dT%H:%M:%SZ")
    files = [(t, t) for t in spec.get("tickers", [])] + sorted(spec.get("aliases", {}).items())
    for name, src in files:
        with open(os.path.join(FX, "fundamentals", src + ".fundamentals.json"), encoding="utf-8") as f:
            d = json.load(f)
        d["ticker"] = name
        d["fetchedAt"] = stamp
        with open(os.path.join(root, "fundamentals", name + ".fundamentals.json"), "w", encoding="utf-8") as f:
            json.dump(d, f)
    for name, text in spec.get("raw", {}).items():
        with open(os.path.join(root, "fundamentals", name + ".fundamentals.json"), "w", encoding="utf-8") as f:
            f.write(text)
    return root


def get_path(doc, path):
    """'results.0.status' style lookup; a list step can also be [key=value], e.g. results.[ticker=KO].status."""
    cur = doc
    for part in path.split("."):
        if part.startswith("[") and part.endswith("]"):
            k, v = part[1:-1].split("=", 1)
            cur = next(x for x in cur if str(x.get(k)) == v)
        elif isinstance(cur, list):
            cur = cur[int(part)]
        else:
            cur = cur[part]
    return cur


def scrub(node, ignore):
    """Drop volatile values. An ignore entry is either a key name, dropped anywhere in the document, or a path from
    the root starting with "$." whose steps are keys, list indexes or "*" (any key or element), e.g. "$.asOf" or
    "$.results.*.dataBranch"."""
    keys = {i for i in ignore if not i.startswith("$.")}
    paths = [i.split(".")[1:] for i in ignore if i.startswith("$.")]

    def walk(n, here):
        live = [p for p in paths if len(p) > len(here) and all(a == "*" or a == str(b) for a, b in zip(p, here))]
        if isinstance(n, dict):
            return {k: walk(v, here + [k]) for k, v in n.items()
                    if k not in keys and not any(len(p) == len(here) + 1 and p[-1] in ("*", k) for p in live)}
        if isinstance(n, list):
            return [walk(v, here + [i]) for i, v in enumerate(n)]
        return n
    return walk(node, [])


_PATHLIKE = re.compile(r"[\w.{}~$-]+(?:\\[\w.{}~$-]+)+")


def normalize(node, subs):
    """Make machine-specific strings stable: localhost ports, the temp dir and the fixture dir become tokens. On Windows,
    backslashes inside path-like runs (name\\name...) become slashes; other backslashes are left alone."""
    if isinstance(node, dict):
        return {k: normalize(v, subs) for k, v in node.items()}
    if isinstance(node, list):
        return [normalize(v, subs) for v in node]
    if not isinstance(node, str):
        return node
    for old, new in subs:
        node = node.replace(old, new)
    if os.sep == "\\":
        node = _PATHLIKE.sub(lambda m: m.group(0).replace("\\", "/"), node)
    return node


def diff(a, b, path="$"):
    """First difference between two JSON values, or None. Numbers use a relative tolerance, but an integer written
    where a fraction was expected (or the reverse) is a difference: both implementations must print numbers alike."""
    if isinstance(a, bool) or isinstance(b, bool):
        return None if a is b else "%s: %r != %r" % (path, a, b)
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        if type(a) is not type(b):
            return "%s: %r != %r (integer vs fraction)" % (path, a, b)
        return None if math.isclose(a, b, rel_tol=REL_TOL, abs_tol=ABS_TOL) else "%s: %r != %r" % (path, a, b)
    if type(a) is not type(b):
        return "%s: type %s != %s (%r vs %r)" % (path, type(a).__name__, type(b).__name__, a, b)
    if isinstance(a, dict):
        if list(a) != list(b):
            missing, extra = [k for k in a if k not in b], [k for k in b if k not in a]
            if missing or extra:
                return "%s: keys missing %s, unexpected %s" % (path, missing, extra)
            return "%s: key order %s != %s" % (path, list(a), list(b))
        for k in a:
            d = diff(a[k], b[k], "%s.%s" % (path, k))
            if d:
                return d
        return None
    if isinstance(a, list):
        if len(a) != len(b):
            return "%s: length %d != %d" % (path, len(a), len(b))
        for i, (x, y) in enumerate(zip(a, b)):
            d = diff(x, y, "%s[%d]" % (path, i))
            if d:
                return d
        return None
    return None if a == b else "%s: %r != %r" % (path, a, b)


def check(op, actual, expected):
    if op == "eq":
        return actual == expected
    if op == "approx":
        return math.isclose(actual, expected, rel_tol=1e-4, abs_tol=1e-6)
    if op == "len":
        return len(actual) == expected
    if op == "contains":
        return expected in actual
    if op == "gt":
        return actual > expected
    if op == "lt":
        return actual < expected
    if op == "le":
        return actual <= expected
    if op == "ge":
        return actual >= expected
    if op == "exists":
        return (actual is not None) == expected
    raise ValueError(op)


class CaseRun:
    """What one case produced: exit code, normalized stdout document (or None), raw stdout/stderr, files left in
    {tmp} (relative paths, "/" separated), the text of the files named in filesEqual (None if missing) and failures of
    `before` steps."""

    def __init__(self):
        self.code, self.doc, self.out, self.err, self.files, self.before_failures = None, None, "", "", [], []
        self.texts = {}


def _file_text(content):
    """What a `files` (or `filesEqual`) entry means on disk: text as is, anything else as compact JSON."""
    return content if isinstance(content, str) else json.dumps(content)


def _expand(a, tmp):
    return a.replace("{fx}", FX).replace("{tmp}", tmp)


def run_case(case, cmd):
    tmp = tempfile.mkdtemp(prefix="vk-")
    res = CaseRun()
    try:
        env = dict(os.environ)
        env.update({
            "VALUEKIT_CACHE_DIR": os.path.join(tmp, "cache"),
            "VALUEKIT_CONFIG": os.path.join(tmp, "config.json"),
            "DOTNET_CLI_TELEMETRY_OPTOUT": "1",
            "DOTNET_NOLOGO": "1",
        })
        for k in ("SEC_USER_AGENT", "VALUEKIT_DATA_URL", "VALUEKIT_SEC_URL", "VALUEKIT_HOME", "VALUEKIT_RETRY_SCALE",
                  "APCA_API_KEY_ID", "APCA_API_SECRET_KEY", "APCA_DATA_URL"):
            env.pop(k, None)
        for k, v in case.get("env", {}).items():
            env[k] = _expand(v, tmp)
        for rel in case.get("dirs", []):
            os.makedirs(os.path.join(tmp, rel), exist_ok=True)
        for rel, content in case.get("files", {}).items():
            path = os.path.join(tmp, rel)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8", newline="\n") as f:
                f.write(_file_text(content))

        servers = []
        if "dataBranch" in case or case.get("noDataBranch") or "dataScript" in case:
            if "dataBranch" in case:
                root = build_data_branch(tmp, case["dataBranch"])
            else:  # a dedicated empty directory: every file is a 404
                root = os.path.join(tmp, "empty-data-branch")
                os.makedirs(root, exist_ok=True)
            servers.append(("VALUEKIT_DATA_URL", Server(root, case.get("dataScript"))))
        if case.get("sec") or "secScript" in case:
            servers.append(("VALUEKIT_SEC_URL", Server(os.path.join(FX, "sec"), case.get("secScript"))))
        if case.get("alpaca") or "alpacaScript" in case:
            servers.append(("APCA_DATA_URL", Server(os.path.join(FX, "alpaca"), case.get("alpacaScript"))))
        for var, srv in servers:
            srv.__enter__()
            env[var] = srv.url
        try:
            for i, pre in enumerate(case.get("before", [])):
                p = subprocess.run(cmd + [_expand(a, tmp) for a in pre], cwd=tmp, env=env, capture_output=True, text=True, timeout=300)
                want = case.get("beforeExit", 0)
                if p.returncode != want:
                    res.before_failures.append("before[%d] %s: exit %d (expected %d)\nstderr:\n%s\nstdout:\n%s"
                                               % (i, pre, p.returncode, want, p.stderr[-2000:], p.stdout[-2000:]))
            proc = subprocess.run(cmd + [_expand(a, tmp) for a in case["args"]], cwd=tmp, env=env, capture_output=True, text=True, timeout=300)
        finally:
            for _, srv in servers:
                srv.__exit__()
        res.code, res.out, res.err = proc.returncode, proc.stdout, proc.stderr
        subs = [(srv.url, "{%s}" % var) for var, srv in servers]
        for path, token in ((os.path.realpath(tmp), "{tmp}"), (tmp, "{tmp}"), (FX, "{fx}")):
            subs.append((path, token))
            if os.sep == "\\":
                subs.append((path.replace("\\", "/"), token))
        try:
            res.doc = normalize(json.loads(proc.stdout), subs)
        except ValueError:
            res.doc = None
        for rel in case.get("filesEqual", {}):
            path = os.path.join(tmp, rel)
            if os.path.isfile(path):
                with open(path, encoding="utf-8", newline="") as f:
                    res.texts[rel] = f.read()
            else:
                res.texts[rel] = None
        for d, _, names in os.walk(tmp):
            for n in names:
                res.files.append(os.path.relpath(os.path.join(d, n), tmp).replace(os.sep, "/"))
        return res
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def load_cases():
    with open(os.path.join(HERE, "cases.json"), encoding="utf-8") as f:
        return json.load(f)["cases"]


GOLDEN_CHANGES = []  # (case name, "new" | "changed: <first difference>") collected by --update-golden


def _write_golden(name, actual):
    gpath = os.path.join(GOLDEN, name + ".json")
    if os.path.exists(gpath):
        with open(gpath, encoding="utf-8") as f:
            d = diff(json.load(f), actual)
        if d:
            GOLDEN_CHANGES.append((name, "changed: " + d))
    else:
        GOLDEN_CHANGES.append((name, "new"))
    os.makedirs(GOLDEN, exist_ok=True)
    with open(gpath, "w", encoding="utf-8", newline="\n") as f:
        json.dump(actual, f, indent=2, ensure_ascii=False)
        f.write("\n")


def _stderr_needles(case):
    spec = case.get("stderr", {}).get("contains", [])
    return [spec] if isinstance(spec, str) else spec


def make_test(case, cmd, update_golden):
    def test(self):
        r = run_case(case, cmd)
        self.assertFalse(r.before_failures, "a `before` step failed:\n" + "\n".join(r.before_failures))
        self.assertEqual(case.get("exit", 0), r.code, "exit code; stderr:\n%s\nstdout:\n%s" % (r.err[-2000:], r.out[-2000:]))
        for needle in _stderr_needles(case):
            self.assertIn(needle, r.err, "stderr should contain %r" % needle)
        for rel in case.get("filesExist", []):
            self.assertIn(rel, r.files, "file %s should exist; files: %s" % (rel, r.files))
        for rel, content in case.get("filesEqual", {}).items():
            self.assertEqual(_file_text(content), r.texts.get(rel), "file %s should be byte-identical to the expected content" % rel)
        for pattern in case.get("filesAbsent", []):
            hits = fnmatch.filter(r.files, pattern)
            self.assertFalse(hits, "no file should match %s; found %s" % (pattern, hits))
        if case.get("stdout", "json") == "none":
            self.assertEqual("", r.out.strip(), "stdout should be empty")
            return
        if r.doc is None:
            self.fail("stdout is not JSON:\n%s\nstderr:\n%s" % (r.out[-2000:], r.err[-2000:]))
        for path, op, expected in case.get("checks", []):
            try:
                actual = get_path(r.doc, path)
            except (KeyError, IndexError, StopIteration, TypeError, ValueError):
                if op == "exists" and expected is False:
                    continue
                self.fail("check %s: path not found in output" % path)
            self.assertTrue(check(op, actual, expected), "check %s %s %r, got %r" % (path, op, expected, actual))
        if not case.get("golden", True):
            return
        actual = scrub(r.doc, case.get("ignore", []))
        if update_golden:
            _write_golden(case["name"], actual)
            return
        gpath = os.path.join(GOLDEN, case["name"] + ".json")
        if not os.path.exists(gpath):
            self.fail("no golden file %s: run with --impl cs --update-golden" % gpath)
        with open(gpath, encoding="utf-8") as f:
            expected_doc = json.load(f)
        d = diff(expected_doc, actual)
        self.assertIsNone(d, "output differs from golden/%s.json: %s" % (case["name"], d))

    test.__doc__ = case.get("why", case["name"])
    return test


def golden_files_test(cases):
    """Every golden file belongs to a case that still uses one, and case names are unique."""
    def test(self):
        names = [c["name"] for c in cases]
        dupes = sorted({n for n in names if names.count(n) > 1})
        self.assertFalse(dupes, "duplicate case names: %s" % dupes)
        wanted = {c["name"] + ".json" for c in cases if c.get("golden", True) and c.get("stdout", "json") != "none"}
        orphans = sorted(f for f in os.listdir(GOLDEN) if f.endswith(".json") and f not in wanted)
        self.assertFalse(orphans, "golden files without a case (delete them or restore the case): %s" % orphans)
    return test


def make_suite(impl, update_golden, name_filter, include_meta):
    cmd = impl_command(impl)
    cases = load_cases()
    attrs = {}
    for case in cases:
        if not name_filter or name_filter in case["name"]:
            attrs["test_" + case["name"].replace("-", "_")] = make_test(case, cmd, update_golden)
    if include_meta and not name_filter:
        attrs["test_golden_files"] = golden_files_test(cases)
    cls = type("ValueKit_%s" % impl, (unittest.TestCase,), attrs)
    return unittest.defaultTestLoader.loadTestsFromTestCase(cls)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--impl", choices=["py", "cs", "both"], default="py")
    ap.add_argument("--update-golden", action="store_true", help="rewrite golden files from this implementation (use --impl cs)")
    ap.add_argument("-k", dest="filter", help="only run cases whose name contains this text")
    ap.add_argument("-v", "--verbose", action="store_true")
    a = ap.parse_args()
    if a.update_golden and a.impl != "cs":
        ap.error("goldens come from the reference implementation: use --impl cs --update-golden")
    impls = ["cs", "py"] if a.impl == "both" else [a.impl]
    suite = unittest.TestSuite(make_suite(i, a.update_golden, a.filter, i == impls[0]) for i in impls)
    result = unittest.TextTestRunner(verbosity=2 if a.verbose else 1).run(suite)
    if a.update_golden:
        changed = [(n, w) for n, w in GOLDEN_CHANGES if w != "new"]
        new = [n for n, w in GOLDEN_CHANGES if w == "new"]
        print("\ngolden files: %d changed, %d new" % (len(changed), len(new)))
        for n, w in changed:
            print("  changed %s: %s" % (n, w[len("changed: "):]))
        for n in new:
            print("  new     %s" % n)
    sys.exit(0 if result.wasSuccessful() else 1)


if __name__ == "__main__":
    main()
