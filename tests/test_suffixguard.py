"""suffixguard -- a test that fails if the LA's tailnet name is in the repo.

Plan: docs/PLANS/loop-cost-and-ops/
2026-09-16-suffixguard-a-test-that-fails-if-the-humans-tailnet-name-is-in-the-repo.md

>>> THIS FILE NEVER CONTAINS THE SECRET. <<< A guard that embeds the value it
guards has published it. The secret is resolved at RUNTIME by
`tools/cc-relay/lib/tailnet_secret.py`, from the live Tailscale interface or a
gitignored local list (`relay/tailnet-suffixes.txt`), and every assertion
below works with COUNTS and BOOLEANS, never the value itself.

THREE THINGS THIS FILE PROVES, EVERY RUN:

  1. `test_positive_controls_every_spelling_is_caught` -- the matcher itself
     works, using a FIXED, non-secret fixture value, independent of whether a
     real secret resolves on this machine. Never skips.
  2. `test_master_has_zero_occurrences_of_the_real_secret` -- the actual
     guard: resolves the real secret, self-checks the matcher against IT
     specifically (so a matcher broken in a way the fixture control cannot
     see still fails loudly, before a silent zero-count "pass" gets a
     chance), then scans every tracked + untracked file and reports its
     denominator. SKIPS, distinctly per source, when neither source exists --
     it never reports that as a pass.
  3. `test_guard_skips_rather_than_passing_when_unresolved` -- forces both
     sources absent (independent of this machine's real state) and proves
     the skip is a pytest SKIP, never a silent PASS.

Run: py -m pytest tests/test_suffixguard.py -v
"""

import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
CC_RELAY = REPO_ROOT / "tools" / "cc-relay"
if str(CC_RELAY) not in sys.path:
    sys.path.insert(0, str(CC_RELAY))
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from lib import api_keys              # noqa: E402
from lib import tailnet_secret as tn  # noqa: E402


#: A FIXTURE value -- NEVER the real secret. Same shape (letters, digits,
#: two dot-separated labels) so the spelling transforms have something real
#: to act on; the `.test`/`.invalid` labels are RFC 2606 reserved-for-testing
#: names, so this string is safe to print, log, or commit and matches no
#: real domain.
_CONTROL_SECRET = "sgfixture42.test.invalid"


# ---------------------------------------------------------------------------
# File enumeration + scan -- tracked and untracked, denominator always
# reported, binary files read as bytes and decoded permissively.
# ---------------------------------------------------------------------------

class ScanResult:
    def __init__(self, files_read, files_skipped, tracked, untracked, hits):
        self.files_read = files_read
        self.files_skipped = files_skipped
        self.tracked = tracked
        self.untracked = untracked
        self.hits = hits  # [(relpath, count), ...] -- NEVER the matched text


def _repo_files(repo_root):
    """(tracked, untracked) relative paths -- both GIT-DERIVED, so nothing
    invisible to git is silently skipped and nothing git ignores is silently
    scanned as though it shipped."""
    tracked = subprocess.run(
        ["git", "-C", str(repo_root), "ls-files"],
        capture_output=True, text=True, check=True,
    ).stdout.splitlines()
    untracked = subprocess.run(
        ["git", "-C", str(repo_root), "ls-files", "--others", "--exclude-standard"],
        capture_output=True, text=True, check=True,
    ).stdout.splitlines()
    return [p for p in tracked if p], [p for p in untracked if p]


def _independent_repo_file_count(repo_root):
    """(tracked, untracked) COUNTS, re-derived from git WITHOUT calling
    `_repo_files` -- calling `_repo_files` again would not be independent,
    because `_repo_files` is exactly the code that could silently truncate
    the enumeration; a second call through the same (possibly broken)
    function would agree with the first one every time. This duplicates the
    two `git ls-files` invocations on purpose, so the comparison in the
    real-secret test below is against a measurement `_repo_files` cannot
    also corrupt. A constant floor (`files_read > 1000`) let a scan that
    silently dropped 76% of the tree -- 1,100 of 4,585 files, with the real
    secret sitting in a file the truncation discarded -- read as a clean
    pass. See the suffixguard R2 handback, finding 3."""
    tracked = subprocess.run(
        ["git", "-C", str(repo_root), "ls-files"],
        capture_output=True, text=True, check=True,
    ).stdout.splitlines()
    untracked = subprocess.run(
        ["git", "-C", str(repo_root), "ls-files", "--others", "--exclude-standard"],
        capture_output=True, text=True, check=True,
    ).stdout.splitlines()
    return len([p for p in tracked if p]), len([p for p in untracked if p])


#: Ruled by SUPERVISOR (Fable) in msg-002502, R3: `_scan` enumerates the tree
#: and then spends several seconds READING every file before
#: `_independent_repo_file_count` re-asks git, so an exact-equality
#: comparison has ZERO tolerance for anything created or deleted in that
#: window -- ordinary loop churn on the shared tree (evidence logs, a
#: handback being written) failed it every time, while a clean worktree with
#: nothing to churn never saw it. 5% is still fifteen times tighter than the
#: defect this check exists to catch: CQ's finding-3 truncation dropped 76%
#: of the tree (1,100 of 4,585 files). See `_assert_total_within_tolerance`.
_SHORTFALL_TOLERANCE_PCT = 0.05


def _assert_total_within_tolerance(result, expected_tracked, expected_untracked,
                                    tolerance_pct=_SHORTFALL_TOLERANCE_PCT):
    """The ONE denominator check, on the TOTAL only (`tracked` and
    `untracked` are each unstable alone -- a file can flip from untracked to
    tracked between the two git calls with the total unchanged): total files
    SCANNED (`files_read + files_skipped`) vs the tree's own total right now
    (`expected_tracked + expected_untracked`, from `_independent_repo_file_count`).

    FAILS ON A SHORTFALL ONLY, and only past `tolerance_pct` of the expected
    total. A SURPLUS (more files at the recount than were scanned) is never a
    failure -- it means a file arrived during the scan's read pass, which is
    ordinary churn, not a defect."""
    total_result = result.files_read + result.files_skipped
    total_expected = expected_tracked + expected_untracked
    shortfall = total_expected - total_result
    tolerance = total_expected * tolerance_pct
    assert shortfall <= tolerance, (
        "suffixguard: files_read(%d) + files_skipped(%d) = %d is %d file(s) "
        "short of the tree's own git count %d (tracked=%d + untracked=%d) -- "
        "that is more than the %.0f%% churn tolerance (%.1f files) -- files "
        "were silently dropped between enumeration and scan"
        % (result.files_read, result.files_skipped, total_result, shortfall,
           total_expected, expected_tracked, expected_untracked,
           tolerance_pct * 100, tolerance))


def _scan(repo_root, needles, files_fn=_repo_files):
    tracked, untracked = files_fn(repo_root)
    seen, paths = set(), []
    for rel in tracked + untracked:
        if rel not in seen:
            seen.add(rel)
            paths.append(rel)
    matcher = tn.compile_matcher(needles)
    files_read = files_skipped = 0
    hits = []
    for rel in paths:
        full = Path(repo_root) / rel
        try:
            data = full.read_bytes()
        except OSError:
            files_skipped += 1
            continue
        files_read += 1
        if matcher is None:
            continue
        # Binary files are read as bytes and decoded PERMISSIVELY, never
        # skipped -- the 2026-09-16 leak included evidence logs.
        text = data.decode("utf-8", errors="replace")
        count = len(matcher.findall(text))
        if count:
            hits.append((rel, count))
    return ScanResult(files_read, files_skipped, len(tracked), len(untracked), hits)


def _run_guard(repo_root, project_root=None, resolve_fn=None):
    """Resolve -> skip-with-reason, OR self-check + scan. The ONE body both
    the real test and the forced-skip proof-test call, so "skip is not a
    silent pass" is proven against the SAME code path the real run uses."""
    resolve_fn = resolve_fn or tn.resolve
    res = resolve_fn(project_root, use_cache=False)
    # >>> TRUTHINESS, NOT `is None` -- the SAME predicate every upstream
    # guard in tailnet_secret.py uses (`... or None`, `if ts_value:`,
    # `if line and ...`). A falsy-but-not-None value (an empty string) must
    # be treated as absent here too, or it scans with an EMPTY needle set,
    # skips the self-check entirely (nothing to iterate), and reports a
    # vacuous PASS. See the suffixguard R2 handback, finding 4/finding 1.
    if not res.value:
        pytest.skip("suffixguard: no secret source available (%s)" % (res.skip_reason,))
    needles = tn.needles_for(res.all_values)
    # Self-check FIRST, against EVERY configured value (`res.all_values`),
    # not just the first (`res.value`): the scan below is built from
    # `all_values`, so a matcher that can see the first configured secret but
    # not a SECOND one must fail here, loudly, before a zero-count "pass"
    # gets a chance to look like success with a real secret sitting in the
    # tree. See the suffixguard R2 handback, finding 2.
    #
    # >>> plain `if`/`pytest.fail`, NEVER `assert`, on this specific check. <<<
    # MEASURED during this slice's own verification: pytest's assertion
    # REWRITER prints the runtime value of every failing sub-expression --
    # `assert matcher.search(probe)` on a FAILURE prints `probe`, and `probe`
    # is built from the real secret. `pytest.fail(msg)` raises without that
    # introspection, so a broken matcher fails loud with NO secret in the
    # failure text. Every OTHER assert in this file is safe because its
    # operands are fixture values, needle COUNTS, or (path, count) pairs --
    # never the secret itself -- so only this check and the own-file scan
    # below need the plain-`if` form.
    matcher = tn.compile_matcher(needles)
    for value_index, secret in enumerate(res.all_values):
        for kind, needle in tn.spelling_needles(secret).items():
            probe = "in-memory probe only, never written to disk: %s" % needle
            found = bool(matcher.search(probe))
            if not found:
                pytest.fail(
                    "suffixguard: positive control failed for spelling %r "
                    "on configured value #%d -- the matcher cannot see its "
                    "OWN secret" % (kind, value_index + 1))
    return _scan(repo_root, needles)


# ---------------------------------------------------------------------------
# 1. Positive controls -- fixed fixture value, run every time, never skips.
# ---------------------------------------------------------------------------

def test_positive_controls_every_spelling_is_caught():
    needles = tn.needles_for([_CONTROL_SECRET])
    matcher = tn.compile_matcher(needles)
    assert matcher is not None, "suffixguard: no needles built from the fixture"
    spellings = tn.spelling_needles(_CONTROL_SECRET)
    assert set(spellings) == set(tn.SPELLING_KINDS)
    for kind, needle in spellings.items():
        haystack = "some log line mentions %s in passing" % needle
        assert matcher.search(haystack), "control failed for spelling: %s" % kind
    # Case-insensitivity is a MATCH MODE (every needle is matched with
    # re.IGNORECASE), not a fifth string -- prove it against the exact
    # spelling specifically, upper-cased.
    upper_haystack = "SOME LOG LINE MENTIONS %s IN PASSING" % spellings["exact"].upper()
    assert matcher.search(upper_haystack), "control failed for case-insensitive spelling"


def test_a_control_string_the_matcher_does_not_claim_is_never_flagged():
    """The device label (`rain-extractor`) is NOT secret and must never be
    flagged -- an ordinary word sharing no spelling with the fixture proves
    the matcher does not fire on everything."""
    needles = tn.needles_for([_CONTROL_SECRET])
    matcher = tn.compile_matcher(needles)
    assert matcher.search("rain-extractor is just the device label") is None


# ---------------------------------------------------------------------------
# 2. The real guard: resolve, self-check, scan, report the denominator.
# ---------------------------------------------------------------------------

def test_master_has_zero_occurrences_of_the_real_secret(capsys):
    result = _run_guard(REPO_ROOT, project_root=str(REPO_ROOT))
    denominator = ("suffixguard denominator: files_read=%d files_skipped=%d "
                    "tracked=%d untracked=%d hits=%d"
                    % (result.files_read, result.files_skipped, result.tracked,
                       result.untracked, len(result.hits)))
    for token in ("files_read=", "files_skipped=", "tracked=", "untracked="):
        assert token in denominator, "suffixguard: denominator not reported"
    # Printed with capture DISABLED, not `print()` + `capsys.readouterr()` --
    # `readouterr()` consumes the buffer, so the old form asserted the
    # tokens existed and then discarded them: no operator running this test,
    # in default OR `-s` capture mode, ever saw the count. See section 9.1
    # of the suffixguard R2 handback.
    with capsys.disabled():
        print(denominator)

    # The floor is DERIVED from the tree at run time, never a constant --
    # see `_independent_repo_file_count` above for why the comparison is not
    # a second call to `_repo_files` itself. The comparison is against the
    # TOTAL only, with a 5% shortfall tolerance -- see
    # `_assert_total_within_tolerance` for why `tracked`/`untracked` are no
    # longer checked separately and why a surplus is not a failure.
    expected_tracked, expected_untracked = _independent_repo_file_count(REPO_ROOT)
    _assert_total_within_tolerance(result, expected_tracked, expected_untracked)
    assert not result.hits, (
        "suffixguard: the secret appears in %d file(s) (path, count): %s"
        % (len(result.hits), result.hits))


def test_self_check_covers_every_configured_value_not_just_the_first(monkeypatch, tmp_path):
    """FINDING 2 pin: the scan is built from `res.all_values` (every
    configured secret) but, before this fix, the self-check only probed
    `res.value` (the first one). A matcher that sees value #1 but not #2 must
    fail HERE, loudly, before a real second secret can sit in the tree with
    every positive control green -- CQ's E9b reproduced exactly that PASS."""
    first = "sgfixture42.test.invalid"
    second = "sgsecondfixture99.test.invalid"

    def _two_values(project_root=None, use_cache=True):
        return tn.Resolution(first, "local-list", [first, second], None)

    # Simulate the bug this finding closed: the needle set silently honours
    # only the first configured value (the same shape as CQ's E9b).
    real_needles_for = tn.needles_for
    monkeypatch.setattr(tn, "needles_for",
                         lambda secrets: real_needles_for(list(secrets)[:1]))

    with pytest.raises(pytest.fail.Exception) as exc_info:
        _run_guard(tmp_path, resolve_fn=_two_values)
    assert "positive control failed" in str(exc_info.value)
    assert "value #2" in str(exc_info.value)


# ---------------------------------------------------------------------------
# 3. The skip path is not the pass path.
# ---------------------------------------------------------------------------

def test_guard_skips_rather_than_passing_when_unresolved(monkeypatch, tmp_path):
    """Forces BOTH sources absent, independent of this machine's real state,
    and proves the result is a pytest SKIP through the SAME `_run_guard` body
    the real test above calls -- never a silently-passing zero-count scan."""
    def _forced_absent(project_root=None, use_cache=True):
        return tn.Resolution(
            None, None, [],
            tn.SkipReason(tailscale="tailscale present but logged out",
                           local_list="no local list"))
    with pytest.raises(pytest.skip.Exception) as exc_info:
        _run_guard(tmp_path, resolve_fn=_forced_absent)
    assert "no secret source available" in str(exc_info.value)


def test_guard_skips_on_a_falsy_but_not_none_value(tmp_path):
    """FINDING 4 pin: the skip predicate must be TRUTHINESS, matching every
    upstream guard in `tailnet_secret.py`, not `is None`. An empty string is
    falsy but not `None` -- before this fix it sailed past the skip check,
    `needles_for([''])` built an EMPTY needle set, the self-check loop had
    nothing to iterate (so it could not fail), and the scan matched zero
    hits against a `None` matcher -- a vacuous PASS with no secret inspected
    at all."""
    def _falsy_resolve(project_root=None, use_cache=True):
        return tn.Resolution(
            "", None, [],
            tn.SkipReason(tailscale="tailscale present but logged out",
                           local_list="no local list"))
    with pytest.raises(pytest.skip.Exception) as exc_info:
        _run_guard(tmp_path, resolve_fn=_falsy_resolve)
    assert "no secret source available" in str(exc_info.value)


def _run_subprocess_snippet(snippet, cwd):
    """Runs `snippet` as `python -c` in a FRESH process, so
    `tailnet_secret._CACHE` starts empty -- the caching bug (finding 1) is a
    property of a single process's module-level state over its lifetime, so
    proving it needs a cold process, not a dict cleared mid-test."""
    return subprocess.run(
        [sys.executable, "-c", snippet],
        capture_output=True, text=True, cwd=str(cwd), timeout=30,
    )


def test_a_failed_resolution_is_not_cached_a_later_success_still_scrubs(tmp_path):
    """FINDING 1, proven in a fresh process: a forced first-call FAILURE must
    NOT poison `resolve()`'s cache -- a successful second call on the same
    process must still resolve (and therefore still scrub). Before this fix,
    one transient Tailscale timeout disabled tailnet redaction for the rest
    of the process, silently, because `resolve()` cached the failed
    `Resolution` exactly as eagerly as a successful one."""
    # Built with string CONCATENATION, never `%` on the whole template -- the
    # snippet's own body prints with `%` formatting, and applying an outer
    # `%` substitution over that text collides with it.
    snippet = (
        "import sys\n"
        "sys.path.insert(0, " + repr(str(CC_RELAY)) + ")\n"
        "sys.path.insert(0, " + repr(str(REPO_ROOT)) + ")\n"
        "from lib import tailnet_secret as tn\n"
        "calls = {'n': 0}\n"
        "def _flaky(project_root, timeout):\n"
        "    calls['n'] += 1\n"
        "    if calls['n'] == 1:\n"
        "        return tn.Resolution(None, None, [],\n"
        "            tn.SkipReason('tailscale present but unreachable', 'no local list'))\n"
        "    return tn.Resolution('sgfixture42.test.invalid', 'tailscale',\n"
        "        ['sgfixture42.test.invalid'], None)\n"
        "tn._resolve_uncached = _flaky\n"
        "first = tn.resolve('.', use_cache=True)\n"
        "second = tn.resolve('.', use_cache=True)\n"
        "print('first_value=%r' % (first.value,))\n"
        "print('second_value=%r' % (second.value,))\n"
        "print('calls=%d' % calls['n'])\n"
    )
    proc = _run_subprocess_snippet(snippet, REPO_ROOT)
    assert proc.returncode == 0, "suffixguard: subprocess proof errored: %s" % proc.stderr
    assert "first_value=None" in proc.stdout, proc.stdout
    assert "second_value='sgfixture42.test.invalid'" in proc.stdout, proc.stdout
    assert "calls=2" in proc.stdout, (
        "suffixguard: the failed first call was served from cache on the "
        "second call -- the cache is poisoning failures again: %s" % proc.stdout)


def test_a_successful_resolution_stays_cached_and_is_not_re_shelled(tmp_path):
    """FINDING 1, the other polarity, proven in a fresh process: this fix
    must not turn a SUCCESSFUL resolution into a fresh shell-out on every
    call -- that is the whole reason the cache exists (measured cost:
    ~0.1s per real `tailscale status --json` call vs ~0.0002s cached)."""
    snippet = (
        "import sys\n"
        "sys.path.insert(0, " + repr(str(CC_RELAY)) + ")\n"
        "sys.path.insert(0, " + repr(str(REPO_ROOT)) + ")\n"
        "from lib import tailnet_secret as tn\n"
        "calls = {'n': 0}\n"
        "def _ok(project_root, timeout):\n"
        "    calls['n'] += 1\n"
        "    return tn.Resolution('sgfixture42.test.invalid', 'tailscale',\n"
        "        ['sgfixture42.test.invalid'], None)\n"
        "tn._resolve_uncached = _ok\n"
        "tn.resolve('.', use_cache=True)\n"
        "tn.resolve('.', use_cache=True)\n"
        "tn.resolve('.', use_cache=True)\n"
        "print('calls=%d' % calls['n'])\n"
    )
    proc = _run_subprocess_snippet(snippet, REPO_ROOT)
    assert proc.returncode == 0, "suffixguard: subprocess proof errored: %s" % proc.stderr
    assert "calls=1" in proc.stdout, (
        "suffixguard: a successful resolution was re-computed instead of "
        "served from cache: %s" % proc.stdout)


def test_skip_reason_is_distinct_per_source_when_both_are_absent(monkeypatch, tmp_path):
    monkeypatch.setattr(tn, "from_tailscale",
                         lambda timeout=3.0: (None, "tailscale present but logged out"))
    monkeypatch.setattr(tn, "local_list_path", lambda project_root=None: tmp_path / "absent.txt")
    res = tn.resolve(str(tmp_path), use_cache=False)
    assert res.value is None
    assert res.skip_reason.tailscale == "tailscale present but logged out"
    assert res.skip_reason.local_list == "no local list"
    assert res.skip_reason.tailscale != res.skip_reason.local_list


def test_skip_reason_names_an_empty_list_distinctly_from_an_absent_one(monkeypatch, tmp_path):
    empty_list = tmp_path / "relay" / "tailnet-suffixes.txt"
    empty_list.parent.mkdir(parents=True, exist_ok=True)
    empty_list.write_text("# nothing but comments\n\n", encoding="utf-8")
    monkeypatch.setattr(tn, "from_tailscale",
                         lambda timeout=3.0: (None, "tailscale not installed"))
    res = tn.resolve(str(tmp_path), use_cache=False)
    assert res.value is None
    assert res.skip_reason.local_list == "local list is empty"
    assert res.skip_reason.tailscale == "tailscale not installed"
    assert res.skip_reason.local_list != res.skip_reason.tailscale


def test_local_list_resolves_when_tailscale_is_absent(monkeypatch, tmp_path):
    """The second source actually works, not just its absence-reason."""
    listing = tmp_path / "relay" / "tailnet-suffixes.txt"
    listing.parent.mkdir(parents=True, exist_ok=True)
    listing.write_text("# a comment\nlocallistfixture.test.invalid\n", encoding="utf-8")
    monkeypatch.setattr(tn, "from_tailscale",
                         lambda timeout=3.0: (None, "tailscale not installed"))
    res = tn.resolve(str(tmp_path), use_cache=False)
    assert res.value == "locallistfixture.test.invalid"
    assert res.source == "local-list"
    assert res.skip_reason is None


# ---------------------------------------------------------------------------
# 4. Scan mechanics: skipped-as-unreadable is a real, distinct count.
# ---------------------------------------------------------------------------

def test_scan_counts_an_unreadable_path_as_skipped_not_read(tmp_path):
    readable = tmp_path / "present.txt"
    readable.write_text("nothing interesting here", encoding="utf-8")

    def _fake_files(repo_root):
        return (["present.txt"], ["missing-on-disk.txt"])

    result = _scan(tmp_path, needles=["never-matches-anything-xyz"], files_fn=_fake_files)
    assert result.files_read == 1
    assert result.files_skipped == 1
    assert result.tracked == 1
    assert result.untracked == 1


def test_scan_reads_binary_content_permissively_rather_than_skipping_it(tmp_path):
    needle = tn.spelling_needles(_CONTROL_SECRET)["exact"]
    binary_path = tmp_path / "evidence.bin"
    # Genuinely invalid UTF-8 bytes (a lone continuation byte) surrounding an
    # otherwise-plain-ASCII occurrence of the needle -- decoding must not
    # raise, and must not cause the file to be treated as unreadable.
    binary_path.write_bytes(b"\xff\xfe" + needle.encode("ascii") + b"\x80\x81")

    def _fake_files(repo_root):
        return ([], ["evidence.bin"])

    result = _scan(tmp_path, needles=[needle], files_fn=_fake_files)
    assert result.files_skipped == 0
    assert result.files_read == 1
    assert result.hits == [("evidence.bin", 1)]


# ---------------------------------------------------------------------------
# 4b. R3 -- the denominator check is a 5% shortfall tolerance on the TOTAL,
# not exact equality on tracked/untracked. Both polarities, both edges.
# ---------------------------------------------------------------------------

def test_denominator_check_still_fails_on_severe_truncation():
    """R2's finding-3 mutant, re-run against the NEW tolerance-based check --
    the fix that made the assertion tolerant of ordinary churn must not also
    make it tolerant of the defect it exists to catch. `_repo_files` is
    truncated to its first 1,100 entries, the same shape as the real
    truncation bug this check was built for (1,100 of 4,585 files -- a 76%
    drop, fifteen times the 5% tolerance)."""
    def _truncated_to_1100(repo_root):
        tracked, untracked = _repo_files(repo_root)
        return (tracked + untracked)[:1100], []

    result = _scan(REPO_ROOT, needles=["never-matches-anything-suffixguard-r3"],
                    files_fn=_truncated_to_1100)
    expected_tracked, expected_untracked = _independent_repo_file_count(REPO_ROOT)
    with pytest.raises(AssertionError, match="short of the tree's own git count"):
        _assert_total_within_tolerance(result, expected_tracked, expected_untracked)


def test_denominator_check_passes_on_a_file_created_during_the_scan(tmp_path):
    """>>> NO LONGER FIRES ON CHURN <<< -- the regression test this dispatch
    does not close without. A file that arrives AFTER `_scan` has captured
    its (tracked, untracked) lists but BEFORE `_independent_repo_file_count`
    re-asks git makes the recount's total ONE HIGHER than what was scanned --
    ordinary churn, not a defect -- and must PASS. Built on a real `tmp_path`
    git repo of 100 tracked files (never the real repo root, per this
    dispatch's HARD RULES) so that a single churned file (1%) sits well
    inside the 5% tolerance -- a 1- or 2-file repo would make ANY single-file
    churn read as a >5% event and prove nothing. Uses a `files_fn` side
    effect that writes the churn file at the exact point in the window R2's
    handback measured between enumeration and recount -- the seam `_scan`
    already takes."""
    subprocess.run(["git", "init", "-q"], cwd=str(tmp_path), check=True)
    subprocess.run(["git", "config", "user.email", "sg-r3@test.invalid"],
                    cwd=str(tmp_path), check=True)
    subprocess.run(["git", "config", "user.name", "sg-r3"], cwd=str(tmp_path), check=True)
    for i in range(100):
        (tmp_path / ("present-%03d.txt" % i)).write_text(
            "nothing interesting here", encoding="utf-8")
    subprocess.run(["git", "add", "-A"], cwd=str(tmp_path), check=True)
    subprocess.run(["git", "commit", "-q", "-m", "seed"], cwd=str(tmp_path), check=True)

    def _files_then_churn(repo_root):
        tracked, untracked = _repo_files(repo_root)
        # The churn: a file created AFTER `_scan` has its lists, BEFORE the
        # independent recount below re-asks git.
        (Path(repo_root) / "arrived-during-scan.txt").write_text(
            "created after _scan enumerated, before the recount", encoding="utf-8")
        return tracked, untracked

    result = _scan(tmp_path, needles=["never-matches-anything-suffixguard-r3"],
                    files_fn=_files_then_churn)
    expected_tracked, expected_untracked = _independent_repo_file_count(tmp_path)
    assert expected_tracked + expected_untracked == (
        result.files_read + result.files_skipped + 1), (
        "test setup broke: expected exactly one surplus file at the recount")
    # No pytest.raises here -- the point of this test IS that this call does
    # not raise.
    _assert_total_within_tolerance(result, expected_tracked, expected_untracked)


def test_denominator_tolerance_passes_just_inside_five_percent():
    """A tolerance is a hole if it is never tested at its edge. total=1000,
    5% tolerance = 50.0 files; a shortfall of 49 is just inside it and must
    pass."""
    result = ScanResult(files_read=951, files_skipped=0, tracked=1000,
                         untracked=0, hits=[])
    _assert_total_within_tolerance(result, expected_tracked=1000, expected_untracked=0)


def test_denominator_tolerance_fails_just_outside_five_percent():
    """The other edge: total=1000, a shortfall of 51 is one file past the 5%
    (50.0-file) tolerance and must fail."""
    result = ScanResult(files_read=949, files_skipped=0, tracked=1000,
                         untracked=0, hits=[])
    with pytest.raises(AssertionError, match="short of the tree's own git count"):
        _assert_total_within_tolerance(result, expected_tracked=1000, expected_untracked=0)


# ---------------------------------------------------------------------------
# 5. api_keys.redact() -- the same source, scrubbing on the way out.
# ---------------------------------------------------------------------------

def _force_single_tailnet_secret(monkeypatch, secret):
    def _resolve(project_root=None, timeout=3.0, use_cache=True):
        return tn.Resolution(secret, "local-list", [secret], None)
    monkeypatch.setattr(tn, "resolve", _resolve)


def test_redact_scrubs_the_exact_tailnet_spelling(monkeypatch):
    _force_single_tailnet_secret(monkeypatch, _CONTROL_SECRET)
    out = api_keys.redact("connecting to %s now" % _CONTROL_SECRET)
    assert _CONTROL_SECRET not in out
    assert "<redacted-tailnet>" in out


def test_redact_scrubs_case_insensitively(monkeypatch):
    _force_single_tailnet_secret(monkeypatch, _CONTROL_SECRET)
    out = api_keys.redact("CONNECTING TO %s NOW" % _CONTROL_SECRET.upper())
    assert _CONTROL_SECRET.upper() not in out
    assert "<redacted-tailnet>" in out


def test_redact_scrubs_the_percent_encoded_and_hyphenated_spellings(monkeypatch):
    _force_single_tailnet_secret(monkeypatch, _CONTROL_SECRET)
    spellings = tn.spelling_needles(_CONTROL_SECRET)
    for kind in ("dots-stripped", "dots-hyphenated", "dots-percent-encoded"):
        text = "seen: %s" % spellings[kind]
        out = api_keys.redact(text)
        assert spellings[kind] not in out, "spelling not scrubbed: %s" % kind
        assert "<redacted-tailnet>" in out


def test_redact_marker_names_the_secret_not_a_key(monkeypatch):
    """`<redacted-api-key>` reads WRONG for a hostname (HARD RULES); the
    tailnet marker must be its own, distinct string."""
    _force_single_tailnet_secret(monkeypatch, _CONTROL_SECRET)
    out = api_keys.redact("host is %s" % _CONTROL_SECRET)
    assert "<redacted-tailnet>" in out
    assert out.count("<redacted-api-key>") == 0


def test_redact_leaves_unrelated_text_untouched(monkeypatch):
    _force_single_tailnet_secret(monkeypatch, _CONTROL_SECRET)
    out = api_keys.redact("rain-extractor is the device label, not a secret")
    assert out == "rain-extractor is the device label, not a secret"


def test_redact_longest_first_prefix_needle_leaves_no_tail(monkeypatch, tmp_path):
    """POSITIVE polarity: a tailnet needle that is a SUPERSTRING of a
    configured API key must be replaced BEFORE the shorter key needle runs,
    or the key's tail would survive inside the (unreplaced) remainder."""
    key = "prefixvalue"
    superstring_secret = "prefixvalueEXTRATAIL"  # contains `key` as a prefix
    keys_file = tmp_path / "relay" / "api-keys.txt"
    keys_file.parent.mkdir(parents=True, exist_ok=True)
    keys_file.write_text("[groq]\n%s\n" % key, encoding="utf-8")
    monkeypatch.setenv("CC_RELAY_API_KEYS", str(keys_file))
    _force_single_tailnet_secret(monkeypatch, superstring_secret)

    out = api_keys.redact("value seen: %s" % superstring_secret, project_root=str(tmp_path))

    assert key not in out, "the api-key's tail survived the tailnet replacement"
    assert superstring_secret not in out
    assert out.count("<redacted-tailnet>") == 1
    assert out.count("<redacted-api-key>") == 0


def test_shortest_first_ordering_WOULD_leave_a_tail(monkeypatch, tmp_path):
    """NEGATIVE polarity, driven through `redact()` ITSELF, not a parallel
    re-implementation of its sort: inverting `api_keys._needle_order` (the
    real function the real code calls) to shortest-first must leave the
    superstring's tail behind. The prior version of this test built both
    orderings inline with `text.replace(...)`, so it stayed green when
    `redact()`'s actual ordering was flipped -- a demonstration of string
    algebra wearing a control's label, not a control on the subject. See the
    suffixguard R2 handback, finding 5."""
    key = "prefixvalue"
    superstring_secret = "prefixvalueEXTRATAIL"  # contains `key` as a prefix
    keys_file = tmp_path / "relay" / "api-keys.txt"
    keys_file.parent.mkdir(parents=True, exist_ok=True)
    keys_file.write_text("[groq]\n%s\n" % key, encoding="utf-8")
    monkeypatch.setenv("CC_RELAY_API_KEYS", str(keys_file))
    _force_single_tailnet_secret(monkeypatch, superstring_secret)
    monkeypatch.setattr(
        api_keys, "_needle_order",
        lambda triples: sorted(triples, key=lambda triple: len(triple[0])))

    out = api_keys.redact("value seen: %s" % superstring_secret, project_root=str(tmp_path))

    assert "EXTRATAIL" in out, (
        "sanity: shortest-first must leave the tail, or this test proves nothing")


# ---------------------------------------------------------------------------
# 6. This file itself contains no occurrence of the secret (covered by the
#    full-repo scan above, since this file is tracked -- named here so the
#    property has its own failure message).
# ---------------------------------------------------------------------------

def test_this_test_file_contains_no_occurrence_of_the_real_secret():
    res = tn.resolve(str(REPO_ROOT), use_cache=False)
    if not res.value:  # same predicate as `_run_guard` -- see finding 4
        pytest.skip("suffixguard: no secret source available (%s)" % (res.skip_reason,))
    needles = tn.needles_for(res.all_values)
    matcher = tn.compile_matcher(needles)
    own_text = Path(__file__).read_text(encoding="utf-8", errors="replace")
    # plain `if`/`pytest.fail`, not `assert` -- a `re.Match` object's own
    # repr includes the matched TEXT, so an assertion-rewrite dump of
    # `matcher.search(own_text)` on a genuine failure would print the very
    # secret this test exists to catch. See the same note in `_run_guard`.
    if matcher.search(own_text) is not None:
        pytest.fail(
            "suffixguard: this test file itself contains the secret it guards")
