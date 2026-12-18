#!/usr/bin/env python3
"""Tests for tools/package_skills.py: bundle layout, reproducibility, the bundled calculator and the SKILL.md bootstrap.

Standard library only:  python tests/test_package_skills.py [-v]
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
PACKAGER = os.path.join(ROOT, "tools", "package_skills.py")
PLUGIN_SKILL_DIR = os.path.join(ROOT, "plugins", "value-investing", "skills", "value-investing")
START = "# --- valuekit bootstrap start ---"
END = "# --- valuekit bootstrap end ---"
STOCKVAL = ["stockval", "--equity", "10", "--apc", "0.2", "--rr", "0.1", "--payout", "0.5"]
# Tools the bootstrap may legitimately need; git, curl and wget are deliberately absent so it must resolve locally.
LOCAL_TOOLS = ("sh bash env dirname basename cat cp mkdir ln ls rm mv chmod readlink pwd test sed grep awk head "
               "tail tr uname mktemp cut sort find printf date touch tee wc id realpath expr true false [").split()


def build(out_dir):
    subprocess.run([sys.executable, PACKAGER, "--out", out_dir], check=True, stdout=subprocess.DEVNULL)
    return os.path.join(out_dir, "value-investing.zip")


def read_bytes(path):
    with open(path, "rb") as f:
        return f.read()


class BundleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="pkgtest-")
        cls.zip_path = build(os.path.join(cls.tmp, "a"))
        cls.extract = os.path.join(cls.tmp, "extracted")
        with zipfile.ZipFile(cls.zip_path) as z:
            cls.names = z.namelist()
            cls.infos = {i.filename: i for i in z.infolist()}
            z.extractall(cls.extract)
        cls.bundle = os.path.join(cls.extract, "value-investing")

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_required_files(self):
        for name in ("value-investing/SKILL.md",
                     "value-investing/skills/company-value-evaluator/SKILL.md",
                     "value-investing/skills/investment-thesis/SKILL.md",
                     "value-investing/skills/portfolio-diversification-audit/SKILL.md",
                     "value-investing/skills/value-candidate-screener/SKILL.md",
                     "value-investing/shared/scripts/valuekit.py",
                     "value-investing/shared/references/thesis-method.md",
                     "value-investing/shared/templates/thesis-report.md",
                     "value-investing/shared/templates/thesis-context.example.json",
                     "value-investing/shared/references/workspace.md",
                     "value-investing/shared/templates/prediction.example.json",
                     "value-investing/shared/templates/retro-report.md",
                     "value-investing/shared/templates/amendments.example.json",
                     "value-investing/LICENSE", "value-investing/NOTICE"):
            self.assertIn(name, self.names)

    def test_valuekit_is_executable(self):
        mode = (self.infos["value-investing/shared/scripts/valuekit.py"].external_attr >> 16) & 0o777
        self.assertEqual(mode, 0o755)

    def test_no_bytecode(self):
        bad = [n for n in self.names if "__pycache__" in n or n.endswith(".pyc")]
        self.assertEqual(bad, [])

    def test_reproducible(self):
        second = build(os.path.join(self.tmp, "b"))
        self.assertEqual(read_bytes(self.zip_path), read_bytes(second))

    def test_bundled_stockval(self):
        script = os.path.join(self.bundle, "shared", "scripts", "valuekit.py")
        out = subprocess.run([sys.executable, script] + STOCKVAL, check=True, capture_output=True, text=True).stdout
        self.assertAlmostEqual(json.loads(out)["value"], 30, places=9)

    def test_bundled_thesis_commands(self):
        """The investment-thesis skill needs `implied` from the bundled calculator: 1000 x 1.1^10 / 15 = 172.92."""
        script = os.path.join(self.bundle, "shared", "scripts", "valuekit.py")
        out = subprocess.run([sys.executable, script, "implied", "--price", "100", "--shares", "10"], check=True, capture_output=True, text=True).stdout
        doc = json.loads(out)
        self.assertEqual(doc["purpose"], "what the current price requires you to believe - not a valuation")
        self.assertAlmostEqual(doc["required"]["freeCashFlow"], 172.92, places=2)


def bootstrap_block():
    with open(os.path.join(PLUGIN_SKILL_DIR, "SKILL.md"), encoding="utf-8") as f:
        text = f.read()
    m = re.search(re.escape(START) + r"\n(.*?)\n[ \t]*" + re.escape(END), text, re.S)
    return None if m is None else START + "\n" + m.group(1) + "\n" + END + "\n"


@unittest.skipIf(os.name == "nt", "the bootstrap is a POSIX shell block")
class BootstrapTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.block = bootstrap_block()
        cls.tmp = tempfile.mkdtemp(prefix="bootstrap-")
        cls.bin = os.path.join(cls.tmp, "bin")
        os.mkdir(cls.bin)
        for tool in LOCAL_TOOLS + ["python3", "python"]:
            real = sys.executable if tool in ("python3", "python") else shutil.which(tool)
            if real:
                os.symlink(real, os.path.join(cls.bin, tool))
        cls.zip_path = build(os.path.join(cls.tmp, "dist"))

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def run_bootstrap(self, skill_dir):
        if self.block is None:
            self.skipTest("entry SKILL.md has no valuekit bootstrap markers yet")
        cwd = tempfile.mkdtemp(dir=self.tmp)
        env = {"PATH": self.bin, "HOME": cwd, "SKILL_DIR": skill_dir, "GIT_TERMINAL_PROMPT": "0",
               "GIT_CONFIG_NOSYSTEM": "1"}
        r = subprocess.run(["sh", "-c", self.block], cwd=cwd, env=env, capture_output=True, text=True, timeout=120)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        vk = os.path.join(cwd, "value-work", ".kit", "vk")
        self.assertTrue(os.path.exists(vk), r.stdout + r.stderr)
        v = subprocess.run([vk, "version"], cwd=cwd, env=env, capture_output=True, text=True, check=True)
        self.assertEqual(json.loads(v.stdout)["version"], "0.2.0")

    def test_bundle_layout(self):
        dest = os.path.join(self.tmp, "unzipped")
        with zipfile.ZipFile(self.zip_path) as z:
            z.extractall(dest)
        self.run_bootstrap(os.path.join(dest, "value-investing"))

    def test_plugin_layout(self):
        self.run_bootstrap(PLUGIN_SKILL_DIR)


if __name__ == "__main__":
    unittest.main()
