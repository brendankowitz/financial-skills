#!/usr/bin/env python3
"""Build dist/value-investing.zip: a self-contained skill bundle for agents that take an uploaded skill folder.

Claude.ai (Settings > Capabilities > Skills, which Claude Duet inherits), the Claude API Skills endpoint and other
SKILL.md loaders expect one folder with SKILL.md at its top. The plugin keeps the shared material two levels up
(plugins/value-investing/shared), so a skill copied on its own loses it. This bundle puts everything inside the
entry skill's folder:

    value-investing/
      SKILL.md                 entry skill (finds ./shared first)
      shared/                  references, templates, valuekit.py (+ valuekit.cs)
      skills/<name>/SKILL.md   the three workflow skills (their ../../shared resolves to value-investing/shared)
      LICENSE, NOTICE

Standard library only:  python3 tools/package_skills.py [--out dist]
"""
import argparse
import os
import zipfile

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
PLUGIN = os.path.join(ROOT, "plugins", "value-investing")
ENTRY = "value-investing"
SKIP_DIRS = {"__pycache__", "bin", "obj"}


def add_tree(z, src, arc):
    for dirpath, dirnames, filenames in os.walk(src):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS and not d.startswith("."))
        for f in sorted(filenames):
            if f.endswith((".pyc", ".DS_Store")):
                continue
            full = os.path.join(dirpath, f)
            add_file(z, full, os.path.join(arc, os.path.relpath(full, src)))


def add_file(z, src, arc):
    info = zipfile.ZipInfo(arc.replace(os.sep, "/"), date_time=(2026, 1, 1, 0, 0, 0))  # reproducible
    info.compress_type = zipfile.ZIP_DEFLATED
    info.external_attr = (0o755 if src.endswith((".py", ".sh")) else 0o644) << 16
    with open(src, "rb") as f:
        z.writestr(info, f.read())


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", default=os.path.join(ROOT, "dist"))
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    path = os.path.join(a.out, ENTRY + ".zip")
    skills = os.path.join(PLUGIN, "skills")
    with zipfile.ZipFile(path, "w") as z:
        add_file(z, os.path.join(skills, ENTRY, "SKILL.md"), ENTRY + "/SKILL.md")
        add_tree(z, os.path.join(PLUGIN, "shared"), ENTRY + "/shared")
        for name in sorted(os.listdir(skills)):
            if name != ENTRY and os.path.isfile(os.path.join(skills, name, "SKILL.md")):
                add_tree(z, os.path.join(skills, name), "%s/skills/%s" % (ENTRY, name))
        add_file(z, os.path.join(PLUGIN, "LICENSE"), ENTRY + "/LICENSE")
        add_file(z, os.path.join(ROOT, "NOTICE"), ENTRY + "/NOTICE")
    with zipfile.ZipFile(path) as z:
        names = z.namelist()
    print("%s (%d files, %d KB)" % (path, len(names), os.path.getsize(path) // 1024))


if __name__ == "__main__":
    main()
