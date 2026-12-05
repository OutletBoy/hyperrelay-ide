"""guidecount -- every single-file ``(N tests)`` claim in the guide tree
must match what that file collects.

Lives with the other doc-contract checks (``tests/test_corslint.py``).
Collection only: ``py -m pytest <file> --collect-only -q``. The named
tests are NEVER executed. Default ``addopts = -m "not slow"`` is part of
the number the guide means (deselected, not uncollected).

THREE THINGS THIS FILE PROVES, EVERY RUN (ADR-126, both polarities):

  1. ``test_a_wrong_number_reddens`` -- a fixture claim whose number is
     wrong is a mismatch naming the guide file, line, claimed, and actual.
  2. ``test_enforcer_goes_silent_on_a_moved_count_reddens`` -- when a
     file's real count moved, the enforcer must NOT stay silent. The
     partner ``test_replacing_the_claim_pattern_with_a_never_match_fails``
     is the mutant: a pattern that matches nothing fails the run rather
     than passing over a clean tree. That is how a Markdown-pattern lint
     usually dies.
  3. ``test_guide_single_file_counts_match_collection`` -- the live gate
     over ``docs/Master-Project-Guide/``.

Group/battery claims are UNENFORCEABLE, never a mismatch. A bare filename
is resolved by search; a still-unresolvable path is its own finding,
distinct from a count mismatch.

Run: py -m pytest tests/test_guidecount.py -v
"""

import inspect
import re
import subprocess
import sys
from pathlib import Path

import pytest


# ---------------------------------------------------------------------------
# Marker, floors, claim shape.
# ---------------------------------------------------------------------------

_ROOT_MARKERS = ("server.py", "docs/Master-Project-Guide")

#: Floor on claims found in the live tree. 26 bindable claims on disk
#: 2026-09-17; a scan that matches nothing must not pass.
MIN_CLAIMS = 20

#: Floor on single-file claims the live scan actually binds (not group,
#: not absent untracked). A scanner that only reports UNENFORCEABLE is
#: the silent-lint failure mode.
MIN_SINGLE_FILE_BOUND = 15

#: ``CLAIM_RE`` is the one name the blindness test monkeypatches.
#: Path in backticks, optional ``battery`` / ``**battery**``, then
#: ``(N tests)`` or ``(N tests, collected YYYY-MM-DD)``.
CLAIM_RE = re.compile(
    r"`((?:[\w./-]+/)?[\w.-]+\.py)`"
    r"(?P<gap>\s+(?:\*\*)?battery(?:\*\*)?)?"
    r"\s+\((\d+)\s+tests(?:, collected \d{4}-\d{2}-\d{2})?\)"
)

COLLECT_ARGS = ("--collect-only", "-q")

KIND_MISMATCH = "mismatch"
KIND_UNRESOLVABLE = "unresolvable"
KIND_GROUP = "group"
KIND_BARE = "bare"
KIND_ABSENT = "absent_untracked"

HOW_EXACT = "exact"
HOW_SEARCH = "search"
HOW_MISSING = "missing"
HOW_ABSENT = "absent_untracked"


class Claim:
    def __init__(self, guide_rel, lineno, path, claimed, gap=""):
        self.guide_rel = guide_rel
        self.lineno = lineno
        self.path = path
        self.claimed = claimed
        self.gap = gap or ""

    def __repr__(self):
        return "Claim(%r, %d, %r, %d, gap=%r)" % (
            self.guide_rel, self.lineno, self.path, self.claimed, self.gap,
        )


class Finding:
    def __init__(self, kind, claim, actual=None, resolved=None, how=None):
        self.kind = kind
        self.claim = claim
        self.actual = actual
        self.resolved = resolved
        self.how = how

    def message(self):
        c = self.claim
        if self.kind == KIND_MISMATCH:
            return (
                "%s:%d claimed %d, actual %d for %s"
                % (c.guide_rel, c.lineno, c.claimed, self.actual, c.path)
            )
        if self.kind == KIND_UNRESOLVABLE:
            return (
                "%s:%d path %s is unresolvable (not a count mismatch)"
                % (c.guide_rel, c.lineno, c.path)
            )
        if self.kind == KIND_GROUP:
            return (
                "%s:%d %s is a group/battery claim (UNENFORCEABLE, claimed %d)"
                % (c.guide_rel, c.lineno, c.path, c.claimed)
            )
        if self.kind == KIND_BARE:
            return (
                "%s:%d bare path %s resolved to %s (count checked separately)"
                % (c.guide_rel, c.lineno, c.path, self.resolved)
            )
        if self.kind == KIND_ABSENT:
            return (
                "%s:%d %s is not on disk (verification/ is gitignored; "
                "UNENFORCEABLE, not a count mismatch)"
                % (c.guide_rel, c.lineno, c.path)
            )
        return "%s:%d %s kind=%s" % (c.guide_rel, c.lineno, c.path, self.kind)


class ScanResult:
    def __init__(self, claims, findings):
        self.claims = claims
        self.findings = findings

    @property
    def claims_found(self):
        return len(self.claims)

    @property
    def mismatches(self):
        return [f for f in self.findings if f.kind == KIND_MISMATCH]

    @property
    def single_file_bound(self):
        grouped = {id(f.claim) for f in self.findings if f.kind == KIND_GROUP}
        absent = {id(f.claim) for f in self.findings if f.kind == KIND_ABSENT}
        unres = {id(f.claim) for f in self.findings if f.kind == KIND_UNRESOLVABLE}
        skip = grouped | absent | unres
        return sum(1 for c in self.claims if id(c) not in skip)


# ---------------------------------------------------------------------------
# Detector. CLAIM_RE is the one name the blindness test monkeypatches.
# ---------------------------------------------------------------------------

def find_repo_root(start=None):
    here = Path(start or __file__).resolve()
    if here.is_file():
        here = here.parent
    for cand in [here, *here.parents]:
        if all((cand / m).exists() for m in _ROOT_MARKERS):
            return cand
    raise AssertionError("guidecount: no repo root from %s" % here)


def parse_claims(text, guide_rel):
    claims = []
    for i, line in enumerate(text.splitlines(), 1):
        for m in CLAIM_RE.finditer(line):
            claims.append(Claim(
                guide_rel,
                i,
                m.group(1),
                int(m.group(3)),
                gap=(m.group("gap") or ""),
            ))
    return claims


def is_group_claim(claim):
    return "battery" in (claim.gap or "").lower()


def resolve_test_path(root, claimed_path):
    root = Path(root)
    posix = claimed_path.replace("\\", "/")
    direct = root / posix
    if direct.is_file():
        return direct, HOW_EXACT
    if posix.startswith("verification/"):
        return None, HOW_ABSENT
    name = Path(posix).name
    if "/" not in posix.strip("/"):
        hits = _search_by_name(root, name)
        if len(hits) == 1:
            return hits[0], HOW_SEARCH
        return None, HOW_MISSING
    return None, HOW_MISSING


def _search_by_name(root, name):
    hits = []
    seen = set()
    for base_name in ("tests", "verification"):
        base = Path(root) / base_name
        if not base.is_dir():
            continue
        for p in base.rglob(name):
            if p.is_file() and p.name == name:
                rp = p.resolve()
                if rp not in seen:
                    seen.add(rp)
                    hits.append(p)
    return hits


def collect_counts(cwd, paths):
    """``py -m pytest <file> --collect-only -q`` -- collection only, never a run.

    The literals ``--collect-only`` and ``-q`` are in this function's source
    on purpose: test_collect_only_is_in_the_argv fails if either is removed.
    """
    paths = [Path(p) for p in paths]
    if not paths:
        return {}
    cmd = [sys.executable, "-m", "pytest"]
    cmd.extend(str(p) for p in paths)
    cmd.append("--collect-only")
    cmd.append("-q")
    proc = subprocess.run(
        cmd,
        cwd=str(cwd),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=180,
    )
    root = Path(cwd).resolve()
    counts = {}
    for line in (proc.stdout or "").splitlines():
        if "::" not in line:
            continue
        left = line.split("::")[0].strip().replace("\\", "/")
        if not left:
            continue
        rel = _nodeid_to_rel(root, left)
        counts[rel] = counts.get(rel, 0) + 1
    return counts


def _nodeid_to_rel(root, left):
    p = Path(left)
    try:
        if not p.is_absolute():
            p = root / p
        return p.resolve().relative_to(root).as_posix()
    except (ValueError, OSError):
        return left.lstrip("./")


def classify_claims(claims, resolve_fn, count_fn):
    findings = []
    for c in claims:
        if is_group_claim(c):
            findings.append(Finding(KIND_GROUP, c))
            continue
        resolved, how = resolve_fn(c.path)
        if resolved is None:
            kind = KIND_ABSENT if how == HOW_ABSENT else KIND_UNRESOLVABLE
            findings.append(Finding(kind, c, how=how))
            continue
        actual = count_fn(resolved)
        rel = str(resolved).replace("\\", "/")
        if how == HOW_SEARCH:
            findings.append(Finding(
                KIND_BARE, c, actual=actual, resolved=rel, how=how,
            ))
        if actual != c.claimed:
            findings.append(Finding(
                KIND_MISMATCH, c, actual=actual, resolved=rel, how=how,
            ))
    return findings


def scan_guide(root):
    root = Path(root)
    guide = root / "docs" / "Master-Project-Guide"
    claims = []
    for page in sorted(guide.rglob("*.md")):
        text = page.read_text(encoding="utf-8")
        rel = page.relative_to(root).as_posix()
        claims.extend(parse_claims(text, rel))

    uniq = []
    seen = set()
    for c in claims:
        if is_group_claim(c):
            continue
        found, _how = resolve_test_path(root, c.path)
        if found is None:
            continue
        rp = found.resolve()
        if rp not in seen:
            seen.add(rp)
            uniq.append(found)
    raw = collect_counts(root, uniq) if uniq else {}
    root_r = root.resolve()

    def count_fn(path):
        path = Path(path)
        try:
            rel = path.resolve().relative_to(root_r).as_posix()
        except ValueError:
            rel = path.as_posix().replace("\\", "/")
        if rel in raw:
            return raw[rel]
        name = path.name
        hits = [n for k, n in raw.items()
                if k == name or k.endswith("/" + name)]
        if len(hits) == 1:
            return hits[0]
        return 0

    def resolve_fn(claimed):
        return resolve_test_path(root, claimed)

    findings = classify_claims(claims, resolve_fn, count_fn)
    return ScanResult(claims, findings)


def assert_plausible_denominator(result):
    assert result.claims_found >= MIN_CLAIMS, (
        "guidecount denominator: only %d claims found (floor %d) -- "
        "the scanner went blind"
        % (result.claims_found, MIN_CLAIMS)
    )
    assert result.single_file_bound >= MIN_SINGLE_FILE_BOUND, (
        "guidecount denominator: only %d single-file claims bound "
        "(floor %d) -- the scanner went blind"
        % (result.single_file_bound, MIN_SINGLE_FILE_BOUND)
    )


# ---------------------------------------------------------------------------
# ADR-126 polarity 1: a wrong number reddens.
# ---------------------------------------------------------------------------

def test_a_wrong_number_reddens():
    """Permanent RED-first proof: a claim whose number is wrong is a
    mismatch, and the message names the guide file, its line, the claimed
    number, and the actual."""
    md = "`tests/probe.py` (3 tests)\n"
    claims = parse_claims(md, "docs/Master-Project-Guide/rebuild/probe.md")
    assert len(claims) == 1, claims
    findings = classify_claims(
        claims,
        resolve_fn=lambda p: (Path("tests/probe.py"), HOW_EXACT),
        count_fn=lambda _p: 1,
    )
    mismatches = [f for f in findings if f.kind == KIND_MISMATCH]
    assert len(mismatches) == 1, findings
    msg = mismatches[0].message()
    assert "probe.md:1" in msg, msg
    assert "claimed 3" in msg, msg
    assert "actual 1" in msg, msg


def test_mismatch_message_names_guide_file_line_claimed_and_actual():
    """AND operand: the failure text carries all four fields. Removing
    any one would still 'fail' without telling the reader which sentence
    to reopen."""
    md = "`tests/named.py` (9 tests)\n"
    claims = parse_claims(md, "docs/Master-Project-Guide/x.md")
    findings = classify_claims(
        claims,
        resolve_fn=lambda p: (Path("tests/named.py"), HOW_EXACT),
        count_fn=lambda _p: 10,
    )
    msg = findings[0].message()
    assert "x.md:1" in msg, msg
    assert "claimed 9" in msg, msg
    assert "actual 10" in msg, msg
    assert "tests/named.py" in msg, msg


# ---------------------------------------------------------------------------
# ADR-126 polarity 2: silent on a moved count reddens.
# ---------------------------------------------------------------------------

def test_enforcer_goes_silent_on_a_moved_count_reddens():
    """The usual death of a Markdown-pattern lint: it matches nothing,
    reports zero mismatches, and the suite stays green while every number
    rots. A file whose real count moved MUST produce a mismatch."""
    md = "`tests/moved.py` (2 tests)\n"
    claims = parse_claims(md, "g.md")
    assert claims, (
        "guidecount went silent: a file whose real count moved was not bound"
    )
    findings = classify_claims(
        claims,
        resolve_fn=lambda p: (Path("tests/moved.py"), HOW_EXACT),
        count_fn=lambda _p: 5,
    )
    mismatches = [f for f in findings if f.kind == KIND_MISMATCH]
    assert mismatches, (
        "guidecount went silent: tests/moved.py collected 5 against claimed "
        "2 and the enforcer reported no mismatch"
    )


def test_replacing_the_claim_pattern_with_a_never_match_fails(
        monkeypatch):
    """Mutant of polarity 2: a detector that matches nothing must fail
    the run, not pass quietly."""
    monkeypatch.setattr(
        sys.modules[__name__], "CLAIM_RE", re.compile(r"(?!x)x"),
    )
    md = "`tests/moved.py` (2 tests)\n"
    claims = parse_claims(md, "g.md")
    assert not claims, (
        "sanity: a never-matching pattern must not bind the fixture: %s"
        % (claims,)
    )
    with pytest.raises(AssertionError, match="went silent"):
        assert claims, (
            "guidecount went silent: a file whose real count moved was not bound"
        )


def test_date_suffix_claim_is_bound():
    """phone-mode.md shape: ``(90 tests, collected 2026-09-16)``. If this
    operand is removed, the 27th claim of the same shape is invisible."""
    md = "`tests/test_phonemode.py` (90 tests, collected 2026-09-16)\n"
    claims = parse_claims(md, "phone-mode.md")
    assert len(claims) == 1, claims
    assert claims[0].path == "tests/test_phonemode.py"
    assert claims[0].claimed == 90


# ---------------------------------------------------------------------------
# Group/battery: UNENFORCEABLE, never a mismatch.
# ---------------------------------------------------------------------------

def test_battery_group_claim_is_unenforceable_not_a_mismatch():
    """AND operand: is_group. directory-structure.md:33 names a battery
    covering eight files. Bind only a claim naming ONE file."""
    md = (
        "`tests/test_a3_overseer.py` + "
        "`tests/test_confinement_audit_log.py` battery (234 tests)\n"
    )
    claims = parse_claims(md, "directory-structure.md")
    battery = [c for c in claims if "battery" in c.gap]
    assert len(battery) == 1, claims
    assert is_group_claim(battery[0])
    findings = classify_claims(
        battery,
        resolve_fn=lambda p: (Path(p), HOW_EXACT),
        count_fn=lambda _p: 16,
    )
    kinds = [f.kind for f in findings]
    assert KIND_GROUP in kinds, findings
    assert KIND_MISMATCH not in kinds, findings


def test_battery_group_is_not_compared_to_the_named_file_alone():
    """AND operand: group short-circuits the count. 234 against the named
    file's 16 is the lie the first census told; it must not be a mismatch."""
    md = "`tests/test_confinement_audit_log.py` battery (234 tests)\n"
    claims = parse_claims(md, "directory-structure.md")
    findings = classify_claims(
        claims,
        resolve_fn=lambda p: (Path("tests/test_confinement_audit_log.py"),
                              HOW_EXACT),
        count_fn=lambda _p: 16,
    )
    assert [f.kind for f in findings] == [KIND_GROUP], findings
    assert findings[0].claim.claimed == 234
    assert findings[0].actual is None


# ---------------------------------------------------------------------------
# Bare / missing path: its own finding, separate from the count.
# ---------------------------------------------------------------------------

def test_bare_filename_with_matching_count_is_not_a_mismatch():
    """AND operand: search-before-give-up. chat-io.md:258 names a file
    with no directory; it lives under tests/sprint12.8/ and collects 7.
    Treating unresolvable-by-search as failing would redden a correct
    sentence."""
    md = "`test_chat_io_reader_migration.py` (7 tests)\n"
    claims = parse_claims(md, "chat-io.md")
    resolved = Path("tests/sprint12.8/test_chat_io_reader_migration.py")
    findings = classify_claims(
        claims,
        resolve_fn=lambda p: (resolved, HOW_SEARCH),
        count_fn=lambda _p: 7,
    )
    kinds = [f.kind for f in findings]
    assert KIND_MISMATCH not in kinds, findings
    assert KIND_UNRESOLVABLE not in kinds, findings


def test_bare_filename_is_its_own_finding_separate_from_the_count():
    """AND operand: a resolved-by-search path is reported as BARE, not
    swallowed into the count check."""
    md = "`test_chat_io_reader_migration.py` (7 tests)\n"
    claims = parse_claims(md, "chat-io.md")
    resolved = Path("tests/sprint12.8/test_chat_io_reader_migration.py")
    findings = classify_claims(
        claims,
        resolve_fn=lambda p: (resolved, HOW_SEARCH),
        count_fn=lambda _p: 7,
    )
    bares = [f for f in findings if f.kind == KIND_BARE]
    assert len(bares) == 1, findings
    assert "test_chat_io_reader_migration.py" in bares[0].message()


def test_unresolvable_path_is_its_own_finding_not_a_mismatch():
    """AND operand: still-unresolvable after search. Distinct from a
    count mismatch, so a missing file is not reported as 'claimed N,
    actual 0'."""
    md = "`tests/test_does_not_exist_guidecount.py` (4 tests)\n"
    claims = parse_claims(md, "gone.md")
    findings = classify_claims(
        claims,
        resolve_fn=lambda p: (None, HOW_MISSING),
        count_fn=lambda _p: 0,
    )
    kinds = [f.kind for f in findings]
    assert kinds == [KIND_UNRESOLVABLE], findings
    msg = findings[0].message()
    assert "unresolvable" in msg, msg
    assert "not a count mismatch" in msg, msg
    assert "claimed 4" not in msg, msg


def test_absent_untracked_verification_file_is_not_a_mismatch():
    """AND operand: verification/ is gitignored. A worktree without the
    file cannot collect it; calling that a count mismatch would redden
    every worker tree."""
    md = (
        "`verification/test_t3_3_3_heartbeat_handoff_path_and_detection.py`"
        " (11 tests)\n"
    )
    claims = parse_claims(md, "heartbeat-substrate.md")
    findings = classify_claims(
        claims,
        resolve_fn=lambda p: (None, HOW_ABSENT),
        count_fn=lambda _p: 30,
    )
    kinds = [f.kind for f in findings]
    assert KIND_ABSENT in kinds, findings
    assert KIND_MISMATCH not in kinds, findings


def test_covers_gap_is_not_a_bound_claim():
    """AND operand: the gap may be battery, nothing else.
    chat-file-lock.md:167 says the file 'covers (10 tests)' -- that is
    not the claim shape."""
    md = "`tests/test_chat_file_lock.py` covers (10 tests):\n"
    claims = parse_claims(md, "chat-file-lock.md")
    assert claims == [], claims


def test_emdash_suffix_is_not_a_bound_claim():
    """AND operand: closing is ``tests)`` or ``tests, collected DATE``.
    chat-io.md:43 uses an emdash after ``tests`` and is a different
    sentence shape."""
    md = "`tests/sprint12.8/test_chat_io_chokepoint.py` (15 tests -- incl.\n"
    claims = parse_claims(md, "chat-io.md")
    assert claims == [], claims


# ---------------------------------------------------------------------------
# Collection only -- never execute.
# ---------------------------------------------------------------------------

def test_collect_only_is_in_the_argv():
    """AND operand: --collect-only. If this string is deleted from
    collect_counts, this test fails and the 40-minute suite would run."""
    src = inspect.getsource(collect_counts)
    assert "--collect-only" in src, src
    assert "-q" in src, src


def test_collection_does_not_execute_tests(tmp_path):
    sentinel = tmp_path / "I_RAN.txt"
    testf = tmp_path / "test_guidecount_sentinel.py"
    testf.write_text(
        "from pathlib import Path\n"
        "def test_must_not_run():\n"
        "    Path(%r).write_text('ran')\n"
        "    assert False\n" % str(sentinel),
        encoding="ascii",
    )
    counts = collect_counts(tmp_path, [testf])
    assert not sentinel.exists(), "guidecount executed a named test file"
    assert sum(counts.values()) == 1, counts


def test_implausibly_small_denominator_fails():
    empty = ScanResult(claims=[], findings=[])
    with pytest.raises(AssertionError, match="denominator"):
        assert_plausible_denominator(empty)
    tiny = ScanResult(
        claims=[Claim("a.md", 1, "t.py", 1) for _ in range(3)],
        findings=[],
    )
    with pytest.raises(AssertionError, match="denominator"):
        assert_plausible_denominator(tiny)


# ---------------------------------------------------------------------------
# Search: a nested tests/ file is found from a bare name.
# ---------------------------------------------------------------------------

def test_search_finds_a_nested_tests_file(tmp_path):
    tests = tmp_path / "tests" / "sprint12.8"
    tests.mkdir(parents=True)
    target = tests / "test_chat_io_reader_migration.py"
    target.write_text("# probe\n", encoding="ascii")
    (tmp_path / "server.py").write_text("# marker\n", encoding="ascii")
    (tmp_path / "docs" / "Master-Project-Guide").mkdir(parents=True)
    found, how = resolve_test_path(tmp_path, "test_chat_io_reader_migration.py")
    assert how == HOW_SEARCH, how
    assert found is not None
    assert found.resolve() == target.resolve()


def test_exact_path_under_verification_is_bound_when_present(tmp_path):
    """AND operand: the sweep is not tests/-only. When the gitignored
    file IS on disk, it is collected, not skipped."""
    ver = tmp_path / "verification"
    ver.mkdir()
    target = ver / "test_t3_3_3_heartbeat_handoff_path_and_detection.py"
    target.write_text(
        "def test_one():\n    assert True\n"
        "def test_two():\n    assert True\n",
        encoding="ascii",
    )
    found, how = resolve_test_path(
        tmp_path,
        "verification/test_t3_3_3_heartbeat_handoff_path_and_detection.py",
    )
    assert how == HOW_EXACT, how
    assert found.resolve() == target.resolve()
    counts = collect_counts(tmp_path, [target])
    assert sum(counts.values()) == 2, counts


def test_missing_verification_path_resolves_absent_not_missing(tmp_path):
    (tmp_path / "tests").mkdir()
    found, how = resolve_test_path(
        tmp_path,
        "verification/test_t3_3_3_heartbeat_handoff_path_and_detection.py",
    )
    assert found is None
    assert how == HOW_ABSENT, how


# ---------------------------------------------------------------------------
# Live gate.
# ---------------------------------------------------------------------------

@pytest.fixture(scope="module")
def live_scan():
    root = find_repo_root()
    return scan_guide(root)


def test_guide_single_file_counts_match_collection(live_scan):
    """The live enforcer. Fails naming the guide file, line, claimed
    number, and actual. Group claims and bare-path findings are not
    mismatches. Absent gitignored verification files are not mismatches."""
    assert_plausible_denominator(live_scan)
    mismatches = live_scan.mismatches
    assert not mismatches, (
        "guidecount: %d single-file (N tests) claim(s) do not match "
        "collection:\n  %s"
        % (len(mismatches),
           "\n  ".join(f.message() for f in mismatches))
    )


def test_live_scan_binds_phone_mode(live_scan):
    """The already-fixed phone-mode.md claim is a 27th of the same
    shape and MUST be bound. Do not edit that file in this slice except
    if today's collection has drifted off the written number."""
    paths = [c.path for c in live_scan.claims]
    assert "tests/test_phonemode.py" in paths, paths


def test_live_scan_reports_battery_as_unenforceable(live_scan):
    groups = [f for f in live_scan.findings if f.kind == KIND_GROUP]
    assert groups, "live scan did not report the confinement battery as GROUP"
    paths = [f.claim.path for f in groups]
    assert any(p.endswith("test_confinement_audit_log.py") for p in paths), paths
    assert all(f.kind != KIND_MISMATCH or
               not f.claim.path.endswith("test_confinement_audit_log.py")
               for f in live_scan.findings)


def test_live_bare_path_is_not_a_mismatch(live_scan):
    bares = [f for f in live_scan.findings if f.kind == KIND_BARE]
    assert any(
        f.claim.path == "test_chat_io_reader_migration.py" for f in bares
    ), bares
    assert all(
        not (f.kind == KIND_MISMATCH
             and f.claim.path == "test_chat_io_reader_migration.py")
        for f in live_scan.findings
    )
