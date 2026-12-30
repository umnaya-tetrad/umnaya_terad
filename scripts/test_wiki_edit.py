"""Run with python scripts/test_wiki_edit.py. Uses only synthetic workspaces."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from wiki_edit import ROLES
ARTICLE = """# Topic

Сверено — 2026-12-10. Test.

{body}

## Источники

[Source](../../README.md)

## Связи

[Other]({other}.md)
"""


class WikiTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = root = Path(temp.name)
        (root / "scripts").mkdir()
        for filename in ["wiki.py", "wiki_catalog.py", "wiki_edit.py"]:
            shutil.copy(Path(__file__).with_name(filename), root / "scripts")
        (root / "README.md").write_text("# Test", encoding="utf8")
        (root / "wiki/pages").mkdir(parents=True)
        for slug, other in [("one", "two"), ("two", "one")]:
            body = "\n\n".join(f"{r} original" for r in ROLES)
            (root / f"wiki/pages/{slug}.md").write_text(
                ARTICLE.format(body=body, other=other), encoding="utf8")
        (root / "wiki/INDEX.md").write_text("[One](pages/one.md)\n[Two](pages/two.md)\n", encoding="utf8")
        (root / "wiki/TEMPLATE.md").write_text("draft", encoding="utf8")
        self.cli("catalog")

    def cli(self, *args, expected=0):
        proc = subprocess.run([sys.executable, "-X", "utf8", "scripts/wiki.py", *args],
                              cwd=self.root, capture_output=True, encoding="utf8")
        self.assertEqual(proc.returncode, expected, proc.stderr)
        return proc.stdout + proc.stderr

    def start(self, role, *args):
        key, name = self.cli("begin", role, *(args or ("one",))).strip().split()
        return key, self.root / name

    def publish(self, key, title, expected=0):
        return self.cli("publish", key, "--summary", title, expected=expected)

    def test_parallel_same_page_and_retry(self):
        work = []
        for role in ROLES:
            key, draft = self.start(role)
            draft.write_bytes(draft.read_text(encoding="utf8").replace(
                role + " original", role + " обновлено").replace("\n", "\r\n").encode("utf8"))
            work.append((key, role))
        with ThreadPoolExecutor(len(ROLES)) as pool:
            list(pool.map(lambda task: self.publish(*task), work))
        self.assertIn("Already applied", self.publish(*work[0]))
        text = (self.root / "wiki/pages/one.md").read_text(encoding="utf8")
        self.assertEqual(text.count("обновлено"), len(ROLES))
        self.assertEqual((self.root / "wiki/LOG.md").read_text(encoding="utf8").count("## "), len(ROLES))
        self.cli("check")

    def test_overlap_and_bad_source(self):
        a, first = self.start("ux")
        b, second = self.start("research")
        for draft, word in [(first, "first"), (second, "second")]:
            draft.write_text(draft.read_text(encoding="utf8").replace("hq original", word), encoding="utf8")
        self.publish(a, "first")
        self.assertIn("Overlapping edits", self.publish(b, "second", 2))
        self.assertIn("first", second.with_name("latest.md").read_text(encoding="utf8"))
        self.assertIn("second", second.read_text(encoding="utf8"))
        key, draft = self.start("hq")
        self.assertIn("first", draft.read_text(encoding="utf8"))
        draft.write_text(draft.read_text(encoding="utf8").replace("README.md", "missing.md"), encoding="utf8")
        self.publish(key, "bad source", 2)
        self.assertEqual((self.root / "wiki/LOG.md").read_text(encoding="utf8").count("## "), 1)
        self.cli("check")

    def test_simultaneous_new_topics_and_local(self):
        def create(name):
            args = ["--local"] if name == "private" else []
            key, draft = self.start("research", name, "--new", *args)
            draft.write_text(ARTICLE.format(body=name, other="one"), encoding="utf8")
            self.publish(key, name)
        with ThreadPoolExecutor(3) as pool:
            list(pool.map(create, ["green", "blue", "private"]))
        index = (self.root / "wiki/INDEX.md").read_text(encoding="utf8")
        for label in ["green", "blue"]:
            self.assertIn(label, index)
        self.assertNotIn("private", index)
        self.assertTrue((self.root / "wiki/local/pages/private.md").exists())
        self.assertNotIn("private", (self.root / "wiki/LOG.md").read_text(encoding="utf8"))
        self.cli("check")

    def test_recover_after_crash(self):
        key, draft = self.start("hq")
        draft.write_text(draft.read_text(encoding="utf8").replace("hq original", "new"), encoding="utf8")
        crash = """import os, sys, runpy
sys.path.insert(0, "scripts")
import wiki_edit
original=wiki_edit.atomic
def fail(path, text):
    if path.name=="LOG.md":
        os._exit(37)
    original(path, text)
wiki_edit.atomic=fail
runpy.run_path("scripts/wiki.py",run_name="__main__")
"""
        result = subprocess.run([sys.executable, "-X", "utf8", "-c", crash, "publish", key,
                                 "--summary", "after crash"], cwd=self.root)
        self.assertEqual(result.returncode, 37)
        self.assertFalse((self.root / "wiki/LOG.md").exists())
        self.cli("check")
        self.publish(key, "after crash")
        self.assertEqual((self.root / "wiki/LOG.md").read_text(encoding="utf8").count("after crash"), 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
