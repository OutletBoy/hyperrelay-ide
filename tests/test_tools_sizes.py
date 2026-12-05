"""The two lints under tools/ that live outside tools/cc-relay/ stay under the
shipping-module soft limit (CLAUDE.md sec-9).

`ModuleSizeTests` (tools/cc-relay/tests) scans only tools/cc-relay/ -- its
`shipping_sources()` feeds other whole-tree guards and is deliberately not
widened -- so `tools/dispatch_profile_lint.py` reached 957 lines unseen
(unfence-fix decision 5, plan check fold 1). The limit is READ from
`tools/cc-relay/lib/size_limits.py`, the one home for the numbers.

Plan: docs/PLANS/skills-upgrade/2026-10-22-unfence-fix-post-merge-review.md.
"""
import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WATCHED = ("tools/dispatch_profile_lint.py", "tools/skill_lint.py")


def _soft_limit():
    path = ROOT / "tools" / "cc-relay" / "lib" / "size_limits.py"
    spec = importlib.util.spec_from_file_location("_hr_size_limits", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.SOFT_LIMIT


def test_the_tools_lints_stay_under_the_soft_limit():
    limit = _soft_limit()
    assert isinstance(limit, int) and limit > 0
    over = []
    for rel in WATCHED:
        path = ROOT / rel
        assert path.is_file(), "%s is gone -- update WATCHED" % rel
        lines = len(path.read_text(encoding="utf-8").splitlines())
        if lines >= limit:
            over.append("%s: %d lines (limit %d)" % (rel, lines, limit))
    assert not over, ("over the sec-9 soft limit -- extract a coherent block "
                      "into tools/cc-relay/lib/: " + "; ".join(over))
