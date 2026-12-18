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

Standard library only; Python 3.9+. No network: SEC and the data branch are served from fixtures on localhost.
"""
import argparse
import datetime
import functools
import http.server
import json
import math
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
SCRIPTS = os.path.join(ROOT, "plugins", "value-investing", "shared", "scripts")
FX = os.path.join(HERE, "fixtures")
GOLDEN = os.path.join(HERE, "golden")
REL_TOL, ABS_TOL = 1e-6, 1e-9


def impl_command(impl):
    if os.environ.get("VALUEKIT_CMD"):
        return shlex.split(os.environ["VALUEKIT_CMD"])
    if impl == "py":
        return [sys.executable, os.path.join(SCRIPTS, "valuekit.py")]
    if impl == "cs":
        return ["dotnet", "run", os.path.join(SCRIPTS, "valuekit.cs"), "--"]
    raise ValueError(impl)


class _Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *a):
        pass


class Server:
    """Serves a directory on 127.0.0.1 for the duration of a case."""

    def __init__(self, directory):
        handler = functools.partial(_Quiet, directory=directory)
        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.url = "http://127.0.0.1:%d" % self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *a):
        self.httpd.shutdown()
        self.httpd.server_close()


def build_data_branch(tmp, tickers, age_days):
    """A fake `data` branch: fixture fundamentals with fetchedAt set relative to now."""
    root = os.path.join(tmp, "databranch")
    os.makedirs(os.path.join(root, "fundamentals"), exist_ok=True)
    stamp = (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=age_days)).strftime("%Y-%m-%dT%H:%M:%SZ")
    for t in tickers:
        with open(os.path.join(FX, "fundamentals", t + ".fundamentals.json"), encoding="utf-8") as f:
            d = json.load(f)
        d["fetchedAt"] = stamp
        with open(os.path.join(root, "fundamentals", t + ".fundamentals.json"), "w", encoding="utf-8") as f:
            json.dump(d, f)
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
    """Drop volatile keys (dates of the run, temp paths) anywhere in the document."""
    if isinstance(node, dict):
        return {k: scrub(v, ignore) for k, v in node.items() if k not in ignore}
    if isinstance(node, list):
        return [scrub(v, ignore) for v in node]
    return node


def diff(a, b, path="$"):
    """First difference between two JSON values, or None. Numbers use a relative tolerance."""
    if isinstance(a, bool) or isinstance(b, bool):
        return None if a is b else "%s: %r != %r" % (path, a, b)
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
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
    raise ValueError(op)


def run_case(case, cmd, update_golden):
    tmp = tempfile.mkdtemp(prefix="vk-")
    try:
        env = dict(os.environ)
        env.update({
            "VALUEKIT_CACHE_DIR": os.path.join(tmp, "cache"),
            "VALUEKIT_CONFIG": os.path.join(tmp, "config.json"),
            "DOTNET_CLI_TELEMETRY_OPTOUT": "1",
            "DOTNET_NOLOGO": "1",
        })
        for k in ("SEC_USER_AGENT", "VALUEKIT_DATA_URL", "VALUEKIT_SEC_URL", "VALUEKIT_HOME"):
            env.pop(k, None)
        for k, v in case.get("env", {}).items():
            env[k] = v.replace("{tmp}", tmp)
        servers = []
        if "dataBranch" in case:
            db = case["dataBranch"]
            servers.append(("VALUEKIT_DATA_URL", Server(build_data_branch(tmp, db["tickers"], db.get("ageDays", 1)))))
        elif case.get("noDataBranch"):
            servers.append(("VALUEKIT_DATA_URL", Server(os.path.join(tmp))))  # empty: every file is a 404
        if case.get("sec"):
            servers.append(("VALUEKIT_SEC_URL", Server(os.path.join(FX, "sec"))))
        for pre in case.get("before", []):
            args = [a.replace("{fx}", FX).replace("{tmp}", tmp) for a in pre]
            subprocess.run(cmd + args, cwd=tmp, env=env, capture_output=True, timeout=300)
        for var, srv in servers:
            srv.__enter__()
            env[var] = srv.url
        try:
            args = [a.replace("{fx}", FX).replace("{tmp}", tmp) for a in case["args"]]
            proc = subprocess.run(cmd + args, cwd=tmp, env=env, capture_output=True, text=True, timeout=300)
        finally:
            for _, srv in servers:
                srv.__exit__()
        out = proc.stdout
        for var, srv in servers:  # random localhost ports -> stable tokens
            out = out.replace(srv.url, "{%s}" % var)
        if os.sep == "\\":
            out = out.replace("\\\\", "/")
        for path, token in ((os.path.realpath(tmp), "{tmp}"), (tmp, "{tmp}"), (FX, "{fx}")):
            p = path.replace("\\", "/") if os.sep == "\\" else path
            out = out.replace(p, token)
        return proc.returncode, out, proc.stderr
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def load_cases():
    with open(os.path.join(HERE, "cases.json"), encoding="utf-8") as f:
        return json.load(f)["cases"]


def make_suite(impl, update_golden, name_filter):
    cmd = impl_command(impl)
    suite = unittest.TestSuite()

    for case in load_cases():
        if name_filter and name_filter not in case["name"]:
            continue

        def test(self, case=case):
            code, out, err = run_case(case, cmd, update_golden)
            self.assertEqual(case.get("exit", 0), code, "exit code; stderr:\n%s\nstdout:\n%s" % (err[-2000:], out[-2000:]))
            if case.get("stdout", "json") == "none":
                return
            try:
                doc = json.loads(out)
            except ValueError:
                self.fail("stdout is not JSON:\n%s\nstderr:\n%s" % (out[-2000:], err[-2000:]))
            for path, op, expected in case.get("checks", []):
                try:
                    actual = get_path(doc, path)
                except (KeyError, IndexError, StopIteration, TypeError):
                    self.fail("check %s: path not found in output" % path)
                self.assertTrue(check(op, actual, expected), "check %s %s %r, got %r" % (path, op, expected, actual))
            if case.get("golden", True):
                ignore = set(case.get("ignore", [])) | {"asOf"} if case.get("ignoreAsOf", True) else set(case.get("ignore", []))
                gpath = os.path.join(GOLDEN, case["name"] + ".json")
                actual = scrub(doc, ignore)
                if update_golden:
                    os.makedirs(GOLDEN, exist_ok=True)
                    with open(gpath, "w", encoding="utf-8", newline="\n") as f:
                        json.dump(actual, f, indent=2, ensure_ascii=False)
                        f.write("\n")
                    return
                if not os.path.exists(gpath):
                    self.fail("no golden file %s: run with --impl cs --update-golden" % gpath)
                with open(gpath, encoding="utf-8") as f:
                    expected_doc = json.load(f)
                d = diff(expected_doc, actual)
                self.assertIsNone(d, "output differs from golden/%s.json: %s" % (case["name"], d))

        test.__doc__ = "[%s] %s" % (impl, case.get("why", case["name"]))
        cls = type("ValueKit_%s" % impl, (unittest.TestCase,), {"test_" + case["name"].replace("-", "_"): test})
        suite.addTest(cls("test_" + case["name"].replace("-", "_")))
    return suite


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
    suite = unittest.TestSuite(make_suite(i, a.update_golden, a.filter) for i in impls)
    result = unittest.TextTestRunner(verbosity=2 if a.verbose else 1).run(suite)
    sys.exit(0 if result.wasSuccessful() else 1)


if __name__ == "__main__":
    main()
