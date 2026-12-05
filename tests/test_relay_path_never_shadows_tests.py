"""No product test imports a helper through the package name `tests`.

tests/ has no __init__.py, so `tests` is a namespace package; tools/cc-relay/tests/
is a REGULAR package of the same name. Once any product test puts tools/cc-relay
on sys.path (17 files do, at the front or the back -- the place does not matter,
a regular package beats a namespace one wherever it sits), every later
`from tests.<x> import ...` in that pytest process resolves to the relay's
package and fails with ModuleNotFoundError. It looks like a flake because it
depends on the order the files ran in (the aimakeup-d precheck refusal,
2026-12-02, on tests/sprint_cache/test_c2_provider_leak_guard.py; LESSONS 322
was the first time).

Pytest already puts tests/ itself on sys.path for every file under it, so a
helper is imported by its own name: `from test_keypool_stream import _ctx`,
`from sprint_cache.test_c2_anthropic_attach import ...`. That name cannot be
shadowed, and it is the name pytest gave the module, so it is not loaded twice.
"""
from __future__ import annotations

import re
from pathlib import Path

TESTS = Path(__file__).resolve().parent
SELF = Path(__file__).resolve()

_VIA_TESTS = re.compile(r"^\s*(from\s+tests(\.|\s+import\b)|import\s+tests\.)")


def imports_via_tests(text):
    """The lines of `text` that import through the package name `tests`."""
    return [line.strip() for line in text.splitlines() if _VIA_TESTS.match(line)]


def test_the_pattern_finds_each_spelling_and_skips_plain_names():
    seen = imports_via_tests(
        "from tests.sprint_cache.test_c2_anthropic_attach import (\n"
        "    from tests.test_keypool_stream import _ctx\n"
        "import tests.test_turn_cancel as tc\n"
        "    from tests import test_engineimports as census\n"
        "from sprint_cache.test_c2_anthropic_attach import (\n"
        "import test_turn_cancel as tc\n"
        "from testsuite import x\n"
        "# from tests.x import y\n")
    assert len(seen) == 4, seen


def test_no_product_test_imports_through_the_tests_package():
    offenders = []
    for path in sorted(TESTS.rglob("*.py")):
        if path.resolve() == SELF or "_quarantine" in path.parts:
            continue
        hits = imports_via_tests(path.read_text(encoding="utf-8", errors="replace"))
        offenders += ["%s: %s" % (path.relative_to(TESTS.parent).as_posix(), h)
                      for h in hits]
    assert offenders == [], (
        "these import through the package name `tests`, which the relay's own "
        "`tests` package shadows once tools/cc-relay is on sys.path -- import "
        "the helper by its own name (pytest puts tests/ on sys.path):\n  "
        + "\n  ".join(offenders))
