"""ADR-108 / ADR-112 -- every plan path the loop names exists on disk.

Finished plans move to docs/PLANS/done/ (ADR-108). A move that leaves a
link behind turns a dispatch's `plan:` line, a plans README, or the ADR
ledger into a pointer at nothing. This test walks the real tree and
fails naming the file and line of every such pointer.

Sources checked (the file set is derived by glob, never a hand list):
  1. every `plan:` line in docs/superpowers/dispatch-queue/**/*.md
  2. every README.md under docs/PLANS/ -- repo-relative `docs/PLANS/...md`
     paths AND relative markdown links to .md files
  3. docs/superpowers/architecture-decision-ledger.md -- repo-relative
     `docs/PLANS/...md` paths

Run alone:  py -m pytest tests/test_plan_links_resolve.py -q
"""

import re
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# A concrete repo-relative plan path. Placeholders such as
# `docs/PLANS/<program>/<file>.md` or globs never match: `<` and `*`
# are outside the character class.
_REPO_PATH = re.compile(r"docs/PLANS/[A-Za-z0-9._/-]+?\.md")
_PLAN_LINE = re.compile(r"^plan:\s*(\S+)")
_MD_LINK = re.compile(r"\]\(([^)\s]+)\)")


def _lines(path):
    return path.read_text(encoding="utf-8", errors="replace").splitlines()


def _exists(root, rel):
    return (Path(root) / rel).is_file()


def dispatch_plan_refs(root):
    """(file, line_no, plan_path) for every `plan:` line in the queue."""
    root = Path(root)
    queue = root / "docs" / "superpowers" / "dispatch-queue"
    refs = []
    for path in sorted(queue.rglob("*.md")):
        for no, line in enumerate(_lines(path), 1):
            m = _PLAN_LINE.match(line)
            # TEMPLATE.md's `docs/PLANS/<program>/...` is a placeholder,
            # not a path: only a concrete path is checked.
            if m and _REPO_PATH.fullmatch(m.group(1)):
                refs.append((path, no, m.group(1)))
    return refs


def readme_refs(root):
    """(file, line_no, repo_relative_path) for each plan a plans README names."""
    root = Path(root)
    refs = []
    for path in sorted((root / "docs" / "PLANS").rglob("README.md")):
        for no, line in enumerate(_lines(path), 1):
            for m in _REPO_PATH.finditer(line):
                refs.append((path, no, m.group(0)))
            for m in _MD_LINK.finditer(line):
                href = m.group(1).split("#", 1)[0]
                if (not href.endswith(".md") or "://" in href
                        or href.startswith("mailto:")
                        or href.startswith("docs/")):
                    continue
                target = (path.parent / href).resolve()
                try:
                    rel = target.relative_to(root.resolve()).as_posix()
                except ValueError:
                    rel = target.as_posix()
                refs.append((path, no, rel))
    return refs


def ledger_refs(root):
    """(file, line_no, path) for each `docs/PLANS/...md` the ledger names."""
    root = Path(root)
    path = root / "docs" / "superpowers" / "architecture-decision-ledger.md"
    refs = []
    if path.is_file():
        for no, line in enumerate(_lines(path), 1):
            for m in _REPO_PATH.finditer(line):
                refs.append((path, no, m.group(0)))
    return refs


def all_refs(root):
    return dispatch_plan_refs(root) + readme_refs(root) + ledger_refs(root)


def broken_messages(root):
    """One sentence per reference whose target is not on disk."""
    root = Path(root)
    messages = []
    for path, no, rel in all_refs(root):
        if not _exists(root, rel):
            try:
                where = path.relative_to(root).as_posix()
            except ValueError:
                where = path.as_posix()
            messages.append("%s:%d names %s, which is not on disk"
                            % (where, no, rel))
    return messages


class PlanLinksResolveTests(unittest.TestCase):

    def test_the_reference_set_is_DERIVED_and_not_empty(self):
        self.assertGreater(len(dispatch_plan_refs(ROOT)), 50,
                           "dispatch plan: census found too few lines -- "
                           "broken denominator")
        self.assertGreater(len(readme_refs(ROOT)), 50,
                           "plans README census found too few links")

    def test_every_named_plan_exists_on_disk(self):
        messages = broken_messages(ROOT)
        self.assertEqual(
            messages, [],
            "%d plan reference(s) point at nothing:\n%s"
            % (len(messages), "\n".join("  - " + m for m in messages)))

    def _tiny_tree(self, tmp):
        root = Path(tmp)
        plans = root / "docs" / "PLANS"
        (plans / "prog").mkdir(parents=True)
        (plans / "done").mkdir()
        (plans / "prog" / "a.md").write_text("# a\n", encoding="utf-8")
        (plans / "README.md").write_text(
            "[a](prog/a.md) and docs/PLANS/prog/a.md\n", encoding="utf-8")
        queue = root / "docs" / "superpowers" / "dispatch-queue"
        queue.mkdir(parents=True)
        (queue / "d.md").write_text(
            "---\nplan: docs/PLANS/prog/a.md\n---\n", encoding="utf-8")
        (queue / "TEMPLATE.md").write_text(
            "---\nplan: docs/PLANS/<program>/<phase>/<file>.md\n---\n",
            encoding="utf-8")
        (root / "docs" / "superpowers"
         / "architecture-decision-ledger.md").write_text(
            "see docs/PLANS/<program>/<file>.md and docs/PLANS/prog/a.md\n",
            encoding="utf-8")
        return root

    def test_a_fully_linked_tree_PASSES(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self._tiny_tree(tmp)
            self.assertEqual(len(all_refs(root)), 4)
            self.assertEqual(broken_messages(root), [])

    def test_a_broken_dispatch_plan_line_FAILS_naming_file_and_line(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self._tiny_tree(tmp)
            d = root / "docs" / "superpowers" / "dispatch-queue" / "d.md"
            d.write_text("---\nx: y\nplan: docs/PLANS/prog/gone.md\n---\n",
                         encoding="utf-8")
            blob = "\n".join(broken_messages(root))
        self.assertIn("dispatch-queue/d.md:3", blob)
        self.assertIn("docs/PLANS/prog/gone.md", blob)

    def test_a_broken_readme_link_FAILS_naming_file_and_line(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self._tiny_tree(tmp)
            r = root / "docs" / "PLANS" / "README.md"
            r.write_text(r.read_text(encoding="utf-8")
                         + "[moved](prog/moved.md)\n", encoding="utf-8")
            blob = "\n".join(broken_messages(root))
        self.assertIn("docs/PLANS/README.md:2", blob)
        self.assertIn("docs/PLANS/prog/moved.md", blob)

    def test_a_broken_ledger_path_FAILS_naming_file_and_line(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self._tiny_tree(tmp)
            led = (root / "docs" / "superpowers"
                   / "architecture-decision-ledger.md")
            led.write_text("ok\nsee docs/PLANS/prog/old.md\n",
                           encoding="utf-8")
            blob = "\n".join(broken_messages(root))
        self.assertIn("architecture-decision-ledger.md:2", blob)
        self.assertIn("docs/PLANS/prog/old.md", blob)


if __name__ == "__main__":
    unittest.main()
