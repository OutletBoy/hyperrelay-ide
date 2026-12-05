"""T5 -- THE NAMED ENFORCER for the flag-role map (ADR-072).

WHY THIS EXISTS, AND WHY IT IS NOT OPTIONAL
--------------------------------------------
The phantom-argument fix ships with a ratified fail direction: **an unclassified
token is NOT a path.** A flag whose role we have not declared stops fabricating,
and the cost is that a genuinely path-valued flag we have not declared is
MISSED. That is the underclaim direction, chosen because a fabricated refusal
names a path the user never typed.

**Which makes ABSENCE silent by design, on code one step from a floor.** Today's
declarations are complete because they were harvested; the exposure is the next
verb added to a write set with a path-valued flag nobody classifies -- the silent
bypass 0d closed, re-opened one layer down at the flag. So the LA ratified the
trade and the enforcer as a PAIR: they land together or not at all.

WHAT IT ASSERTS, AND ON WHICH AXIS
------------------------------------
1. Every path-bearing verb resolves to exactly ONE deliberate classification.
   Fail on ABSENCE, by name -- absence is what an enumeration cannot see.
2. Both declared axes (role, arity) are internally coherent and neither dangles.
3. The arity sets the resolver passes to `_scan_options` are DERIVED, proven by
   moving the table at test time and watching the RESOLVED EFFECTS move.
4. The declared roster matches each tool's OWN `--help`, re-harvested at test
   time, in BOTH directions. Undeclared arg-taking flag -> a phantom path or a
   missed one; over-declared -> a real file operand is eaten.
5. The verbs deliberately left undeclared are still un-oracle-able here, so a
   declaration that has quietly become measurable fails rather than lingers.

HONEST SCOPE, so a green run is not over-read
-----------------------------------------------
This pins the flag roster's COMPLETENESS and ARITY, not the correctness of each
ROLE. `grep -f` being PATH-READ rather than PATTERN is a judgment the behavioural
tripwires in `test_phantom_argument_roles.py` pin, and a WRONG role assigned to a
token that IS in the roster is invisible here by construction.

ORACLE PROVENANCE (ADR-022): the tools themselves, executed at test time. Never
our code, never the ruling packet's tables.
"""
from __future__ import annotations

import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from server.engine_rebuild.confinement import shell_flag_roles as roles_mod
from server.engine_rebuild.confinement import shell_verb_effects as verbs_mod
from server.engine_rebuild.confinement.effects import resolve_effects


# ======================================================================
# The roster, DERIVED from the module's own collections at test time
# ======================================================================

def _path_bearing_roster() -> set[str]:
    """Every verb the resolver treats as path-bearing.

    Read out of the module's `_SHELL_*_VERBS` NAMESPACE rather than from a list
    written here: a collection added tomorrow joins this denominator the moment
    it is declared, so the enforcer cannot be outrun by adding a set it was
    never told about. `_SHELL_SRC_DEST_VERBS` is a dict, and iterating it yields
    its keys, which are the verbs.
    """
    return {
        verb
        for name, value in vars(verbs_mod).items()
        if name.startswith("_SHELL_") and name.endswith("_VERBS")
        for verb in value
    }


def test_the_roster_derivation_is_not_vacuous():
    """A zero denominator is a broken probe, not a pass. Everything below reads
    this set, so it gets its own guard rather than an inline `assert roster`."""
    roster = _path_bearing_roster()
    assert len(roster) >= 30, roster
    for known in ("grep", "touch", "cp", "sed", "tar", "rm"):
        assert known in roster, (known, sorted(roster))


def test_every_path_bearing_verb_has_exactly_one_deliberate_classification():
    """THE ENFORCER. A verb added to any `_SHELL_*_VERBS` collection must land
    in exactly one of four declarations, and a verb in none of them fails HERE,
    BY NAME -- which is the whole point, because under the ratified fail
    direction its undeclared path-valued flags would simply stop emitting and
    nothing else in the system would notice.
    """
    classified = {
        "declared roles": set(roles_mod._VERB_FLAG_ROLES),
        "own grammar": set(roles_mod._VERBS_WITH_OWN_GRAMMAR),
        "non-GNU spelling": set(roles_mod._VERBS_WITH_NON_GNU_SPELLING),
        "unmeasured grammar": set(roles_mod._VERBS_WITH_UNMEASURED_FLAG_GRAMMAR),
    }
    roster = _path_bearing_roster()

    unclassified = sorted(roster - set().union(*classified.values()))
    assert not unclassified, (
        f"path-bearing verbs with no deliberate flag classification: "
        f"{unclassified}. Declare each one's arg-taking flags and roles in "
        f"shell_flag_roles._VERB_FLAG_ROLES, or add it to one of the named "
        f"exception sets in shell_flag_roles with its reason. Leaving it out "
        f"is the ONE outcome the ratified fail direction makes silent."
    )

    doubled = sorted(
        verb for verb in roster
        if sum(verb in members for members in classified.values()) > 1
    )
    assert not doubled, (
        f"verbs claimed by two classifications at once: {doubled} -- the "
        f"reader cannot tell which one governs")

    stray = sorted(set().union(*classified.values()) - roster)
    assert not stray, (
        f"flag declarations for verbs no collection bears paths for: {stray}. "
        f"A declaration nobody reads is the next reader's false assurance.")


# ======================================================================
# Axis hygiene -- both declared axes, neither dangling
# ======================================================================

def test_every_declared_role_is_one_of_the_four():
    bad = {
        (verb, flag, role)
        for verb, flags in roles_mod._VERB_FLAG_ROLES.items()
        for flag, role in flags.items()
        if role not in roles_mod.ROLES
    }
    assert not bad, f"roles outside the ratified four: {sorted(bad)}"


def test_the_arity_axis_never_dangles():
    """`_VERB_OPTIONAL_FLAGS` is the second axis and it is declared separately
    ON PURPOSE -- each fails in its own direction. An optional-arity entry for a
    flag with no role is a half-declaration: the resolver would never consume
    the token, so the entry silently does nothing."""
    for verb, optional in roles_mod._VERB_OPTIONAL_FLAGS.items():
        declared = set(roles_mod._VERB_FLAG_ROLES.get(verb, {}))
        assert optional <= declared, (
            f"{verb}: optional-arity flags with no declared role: "
            f"{sorted(optional - declared)}")


def test_the_pattern_supplying_axis_never_dangles():
    for verb, supplying in roles_mod._VERB_PATTERN_SUPPLYING_FLAGS.items():
        declared = set(roles_mod._VERB_FLAG_ROLES.get(verb, {}))
        assert supplying <= declared, (
            f"{verb}: pattern-supplying flags with no declared role: "
            f"{sorted(supplying - declared)} -- a flag the resolver never "
            f"consumes cannot free the positionals it claims to free")


def test_the_conditional_positional_class_is_derived_from_that_axis():
    """One declaration, two facts. A verb's first positional is a pattern
    exactly when the verb has flags that could have supplied one instead, so the
    two can never disagree."""
    assert (roles_mod._VERB_FIRST_POSITIONAL_IS_PATTERN
            == frozenset(roles_mod._VERB_PATTERN_SUPPLYING_FLAGS))


def test_no_src_dest_verb_declares_a_path_flag_the_branch_cannot_emit():
    """The named guard on a deliberate gap.

    `-t`'s role is PATH-WRITE, but the flag ALSO inverts which operands are
    sources -- a grammar rule no per-flag role expresses -- so the src/dest
    branch emits that operand itself and does NOT run the generic role emitter.
    A second path-valued flag added to `cp`/`mv`/`install` would therefore have
    no emitter at all and would vanish. It fails here instead.

    The expected pair is TEST DATA (`cp --help`: *"-t, --target-directory=
    DIRECTORY"*), never read back out of the module under test.
    """
    for verb in verbs_mod._SHELL_SRC_DEST_VERBS:
        path_flags = {
            flag for flag, role in roles_mod._VERB_FLAG_ROLES.get(verb, {}).items()
            if role in roles_mod.PATH_ROLES
        }
        assert path_flags <= {"t", "--target-directory"}, (
            f"{verb} declares a path-valued flag the src/dest branch has no "
            f"emitter for: {sorted(path_flags - {'t', '--target-directory'})}. "
            f"Either route it through _role_entries or emit it in the branch.")


# ======================================================================
# The derivation is LIVE, proven end-to-end rather than structurally
# ======================================================================

def test_the_arity_sets_track_the_role_table_instead_of_restating_it(tmp_path, monkeypatch):
    """Move the table at test time and the RESOLVED EFFECTS must move.

    A set frozen at import would pass a structural comparison by accident on the
    day it was written and drift silently afterwards, which is the defect this
    whole file exists to refuse. So the check drives `resolve_effects` -- the
    production entry point -- rather than comparing two collections.

    `cat` is the subject because it declares no arg-taking flags at all, so the
    before/after difference can only come from the injection.
    """
    before = _paths(tmp_path, "cat -Q /etc/passwd notes.txt")
    assert "/etc/passwd" in before, (
        "precondition: with no declaration, `-Q`'s neighbour is an ordinary "
        f"operand and resolves as a path -- otherwise this probe is vacuous: {before}")

    patched = dict(roles_mod._VERB_FLAG_ROLES)
    patched["cat"] = {"Q": roles_mod.VALUE, "--quokka": roles_mod.VALUE}
    monkeypatch.setattr(roles_mod, "_VERB_FLAG_ROLES", patched)

    assert "Q" in roles_mod.short_required("cat")
    assert "--quokka" in roles_mod.long_required("cat")
    after = _paths(tmp_path, "cat -Q /etc/passwd notes.txt")
    assert "/etc/passwd" not in after, (
        f"the injected declaration did not reach the resolver, so the arity "
        f"sets are restated somewhere rather than derived: {after}")
    assert any(p.endswith("notes.txt") for p in after), after
    detached_long = _paths(tmp_path, "cat --quokka /etc/passwd notes.txt")
    assert "/etc/passwd" not in detached_long, detached_long


def test_the_sealed_arity_constants_are_derived_from_the_same_table(monkeypatch):
    """`_SED_ARG_TAKING` and `_SRC_DEST_ARG_TAKING` are read by name elsewhere
    (0d's own tests), so they survive as module constants -- but as DERIVED
    ones. Re-deriving them under an injected table proves that."""
    patched = {verb: dict(flags) for verb, flags
               in roles_mod._VERB_FLAG_ROLES.items()}
    patched["sed"]["Y"] = roles_mod.VALUE
    patched["cp"]["Z"] = roles_mod.VALUE
    monkeypatch.setattr(roles_mod, "_VERB_FLAG_ROLES", patched)
    assert "Y" in roles_mod.short_required("sed")
    assert "Z" in frozenset().union(
        *(roles_mod.short_required(v) for v in verbs_mod._SHELL_SRC_DEST_VERBS))


def _paths(tmp_path, command: str) -> list[str]:
    es = resolve_effects("bash", {"command": command}, str(tmp_path))
    return [e.path for e in es.effects if e.source != "cwd"]


# ======================================================================
# The --help oracle -- exact coverage, both directions, at test time
# ======================================================================

_SPEC_SPLIT = re.compile(r"\s{2,}")
_SHORT_ATTACHED = re.compile(r"^-([A-Za-z0-9])\[.+\]$")
_SHORT_DETACHED = re.compile(r"^-([A-Za-z0-9])\s+\S.*$")
_SHORT_BARE = re.compile(r"^-([A-Za-z0-9])$")
_LONG = re.compile(r"^(--[A-Za-z0-9][A-Za-z0-9-]*)(\[=|=)?")

_REQUIRED, _OPTIONAL, _NONE = "required", "optional", "none"


def _gnu_bin_dir(git_exe):
    """Git for Windows' bundled GNU tools folder (`<git>/usr/bin`), found from
    the `git` executable's own location, or None.

    The nightly's PATH carries `git` but not Git's `usr/bin`, so a bare `sort`
    resolves to Windows' own and every other GNU verb is missing (nightly-a
    group P). Both install layouts put `usr/bin` beside the folder that holds
    git: `<git>/cmd/git.exe` and `<git>/mingw64/bin/git.exe` (and Git Bash's
    own `<git>/usr/bin/git.exe` resolves to itself). Nothing is added to any
    PATH: the harvester passes the tool's full path.
    """
    if not git_exe:
        return None
    exe = Path(git_exe).resolve()
    for root in exe.parents[1:3]:
        candidate = root / "usr" / "bin"
        if candidate.is_dir():
            return candidate
    return None


_GNU_DIR = _gnu_bin_dir(shutil.which("git"))
NO_GNU_REASON = ("no GNU tools on this box: git's usr/bin was not found beside "
                 "cmd/ or mingw64/bin/, and PATH has none")


def _tool(verb: str, gnu_dir=None):
    """Full path of *verb*: Git's GNU copy first, else whatever PATH holds."""
    gnu_dir = _GNU_DIR if gnu_dir is None else gnu_dir
    if gnu_dir is not None:
        for name in (f"{verb}.exe", verb):
            if (Path(gnu_dir) / name).is_file():
                return str(Path(gnu_dir) / name)
    return shutil.which(verb)


def _harvest(verb: str):
    """`({"required": ..., "optional": ...}, None)` from *verb*'s own `--help`,
    or `(None, reason)` when this box cannot supply that oracle.

    THE PARSE IS GNU'S OWN CONVENTION, and the one rule that matters is that a
    short option and the long option beside it on the SAME LINE are ONE option:
    coreutils writes `-n, --lines=[-]NUM`, so the arity lives on the long
    spelling and a short-only reading would call `-n` argument-free -- the
    direction that leaves a phantom behind.

    A spelling documented BOTH bare and with a value is OPTIONAL-arg. That is
    not a nicety: `sort --help` writes `-c, --check, --check=diagnose-first`,
    and reading `-c` as mandatory would make `sort -c f.txt` eat its own file.
    Confirmed by execution -- `sort -c f.txt` returns 0 having checked f.txt,
    while `grep -C foo f.txt` reports "invalid context length argument" because
    `-C` really did consume `foo`.
    """
    exe = _tool(verb)
    if not exe:
        return None, "binary not on PATH"
    try:
        out = subprocess.run([exe, "--help"], capture_output=True, text=True,
                             timeout=30, stdin=subprocess.DEVNULL)
    except Exception as exc:                                   # pragma: no cover
        return None, f"probe failed: {exc}"
    text = (out.stdout or "") + "\n" + (out.stderr or "")
    if not re.search(r"^\s+--help\b", text, re.M):
        return None, "help output is not GNU-shaped"

    lines: list[tuple[list[tuple[str, str]], list[str]]] = []
    long_arity: dict[str, set[str]] = {}
    for raw in text.splitlines():
        if not re.match(r"^\s+-", raw):
            continue
        spec = _SPEC_SPLIT.split(raw.strip(), 1)[0].rstrip(",")
        shorts: list[tuple[str, str]] = []
        longs: list[str] = []
        for item in (p.strip() for p in spec.split(",")):
            if not item.startswith("-"):
                continue
            if item.startswith("--"):
                m = _LONG.match(item)
                if not m:
                    continue
                name, eq = m.group(1), m.group(2)
                long_arity.setdefault(name, set()).add(
                    _OPTIONAL if eq == "[=" else _REQUIRED if eq == "=" else _NONE)
                longs.append(name)
            elif _SHORT_BARE.match(item):
                shorts.append((_SHORT_BARE.match(item).group(1), _NONE))
            elif _SHORT_ATTACHED.match(item):
                shorts.append((_SHORT_ATTACHED.match(item).group(1), _OPTIONAL))
            elif _SHORT_DETACHED.match(item):
                shorts.append((_SHORT_DETACHED.match(item).group(1), _REQUIRED))
        lines.append((shorts, longs))

    resolved: dict[str, str] = {}
    for name, seen in long_arity.items():
        resolved[name] = (
            _OPTIONAL if (_OPTIONAL in seen or (_REQUIRED in seen and _NONE in seen))
            else _REQUIRED if _REQUIRED in seen else _NONE)

    required = {n for n, a in resolved.items() if a == _REQUIRED}
    optional = {n for n, a in resolved.items() if a == _OPTIONAL}
    for shorts, longs in lines:
        line_arity = _NONE
        for name in longs:
            arity = resolved.get(name, _NONE)
            if arity == _OPTIONAL:
                line_arity = _OPTIONAL
                break
            if arity == _REQUIRED:
                line_arity = _REQUIRED
        for letter, own in shorts:
            arity = own if own != _NONE else line_arity
            if arity == _REQUIRED:
                required.add(letter)
            elif arity == _OPTIONAL:
                optional.add(letter)
    return {"required": required, "optional": optional}, None


def test_the_help_harvester_reproduces_two_independently_sealed_sets():
    """The harvester's OWN control, and it runs first for a reason: everything
    below trusts this parse, so a silently-wrong parse would turn the coverage
    assertions into noise that reads like coverage.

    Both expectations predate this slice and were oracled by other hands:
    `_SED_ARG_TAKING` was `frozenset("efl")` with `frozenset("i")` optional, and
    the src/dest union was `frozenset("Stgmo")` -- each read off the same
    `--help` text a session earlier, by a different reader. Reproducing them
    from a fresh parse is the cheapest available evidence that the parse is
    right rather than merely self-consistent.
    """
    sed, why = _harvest("sed")
    if sed is None:
        pytest.skip(f"sed's --help is not reachable here: {why}")
    assert {c for c in sed["required"] if len(c) == 1} == set("efl"), sed
    assert {c for c in sed["optional"] if len(c) == 1} == set("i"), sed

    union: set[str] = set()
    for verb in ("cp", "mv", "install"):
        harvested, why = _harvest(verb)
        if harvested is None:
            pytest.skip(f"{verb}'s --help is not reachable here: {why}")
        union |= {c for c in harvested["required"] if len(c) == 1}
    assert union == set("Stgmo"), union


def test_the_declared_flag_roster_matches_each_tools_own_help():
    """ADR-072's enforcer against ADR-022's oracle.

    Does NOT restate the roster: it re-derives each verb's arg-taking spellings
    from the tool at test time and fails on ABSENCE IN EITHER DIRECTION, which
    is the one thing an enumeration cannot see for itself.

    Both directions cost something real and different. An UNDECLARED
    argument-taking flag leaves its value bound positionally -- a phantom path,
    or (with the role map in place) a silently missed one. An OVER-DECLARED flag
    eats the operand after it, and that operand is usually a real file.
    """
    checked, skipped, problems = [], [], []
    for verb, declared_roles in sorted(roles_mod._VERB_FLAG_ROLES.items()):
        harvested, why = _harvest(verb)
        if harvested is None:
            skipped.append(f"{verb} ({why})")
            continue
        checked.append(verb)
        declared_all = set(declared_roles)
        declared_optional = set(roles_mod._VERB_OPTIONAL_FLAGS.get(verb, frozenset()))
        live_all = harvested["required"] | harvested["optional"]
        if declared_all != live_all:
            problems.append(
                f"{verb}: undeclared arg-taking flags "
                f"{sorted(live_all - declared_all)} / declared but not "
                f"documented {sorted(declared_all - live_all)}")
        if declared_optional != harvested["optional"]:
            problems.append(
                f"{verb}: optional-arity axis has drifted -- documented "
                f"{sorted(harvested['optional'])}, declared "
                f"{sorted(declared_optional)}")

    if not checked and _GNU_DIR is None:
        pytest.skip(NO_GNU_REASON)
    assert len(checked) >= 12, (
        f"the oracle reached only {len(checked)} of "
        f"{len(roles_mod._VERB_FLAG_ROLES)} declared verbs, so a green run here "
        f"would be the appearance of coverage rather than coverage. "
        f"Unreachable: {skipped}")
    assert not problems, "\n".join(problems)


def _fake_git(tmp_path, *exe_parts):
    root = tmp_path / "Git"
    exe = root.joinpath(*exe_parts)
    exe.parent.mkdir(parents=True)
    exe.write_bytes(b"")
    return root, exe


@pytest.mark.parametrize("layout", [("cmd", "git.exe"), ("mingw64", "bin", "git.exe")],
                         ids=["beside-cmd", "beside-mingw64-bin"])
def test_gnu_tools_are_found_from_either_git_layout(tmp_path, layout):
    root, exe = _fake_git(tmp_path, *layout)
    (root / "usr" / "bin").mkdir(parents=True)
    assert _gnu_bin_dir(str(exe)) == (root / "usr" / "bin").resolve()


def test_no_gnu_tools_folder_or_no_git_is_none(tmp_path):
    _root, exe = _fake_git(tmp_path, "cmd", "git.exe")
    assert _gnu_bin_dir(str(exe)) is None
    assert _gnu_bin_dir(None) is None


def test_the_gnu_copy_wins_over_a_same_named_tool_on_path(tmp_path):
    gnu = tmp_path / "usr" / "bin"
    gnu.mkdir(parents=True)
    (gnu / "sort.exe").write_bytes(b"")
    assert _tool("sort", gnu) == str(gnu / "sort.exe")
    assert _tool("no-such-verb-anywhere", gnu) is None


def test_the_roster_check_skips_with_the_reason_when_no_gnu_tool_is_found(monkeypatch):
    module = sys.modules[__name__]
    monkeypatch.setattr(module, "_harvest", lambda verb: (None, "binary not on PATH"))
    monkeypatch.setattr(module, "_GNU_DIR", None)
    with pytest.raises(pytest.skip.Exception, match="no GNU tools on this box"):
        test_the_declared_flag_roster_matches_each_tools_own_help()


def test_the_roster_check_still_fails_when_git_tools_exist_but_reach_nothing(
        monkeypatch, tmp_path):
    module = sys.modules[__name__]
    monkeypatch.setattr(module, "_harvest", lambda verb: (None, "binary not on PATH"))
    monkeypatch.setattr(module, "_GNU_DIR", tmp_path)
    with pytest.raises(AssertionError, match="oracle reached only 0"):
        test_the_declared_flag_roster_matches_each_tools_own_help()


def test_the_undeclared_verbs_are_still_beyond_this_boxs_oracle():
    """The other half of the deliberate-classification contract.

    `_VERBS_WITH_NON_GNU_SPELLING` and `_VERBS_WITH_UNMEASURED_FLAG_GRAMMAR`
    both say, in effect, "no GNU flag roster was declared for this verb and here
    is why". If one of them becomes harvestable -- a PowerShell spelling that
    now resolves to a GNU binary, a tool newly installed -- the reason has
    expired and the declaration is a stale assurance rather than an honest gap.
    Failing here is the correct direction: it asks for the work, by name.
    """
    became_measurable = []
    for verb in sorted(roles_mod._VERBS_WITH_NON_GNU_SPELLING
                       | roles_mod._VERBS_WITH_UNMEASURED_FLAG_GRAMMAR):
        harvested, _why = _harvest(verb)
        if harvested is not None:
            became_measurable.append(verb)
    assert not became_measurable, (
        f"these verbs now publish a GNU --help on this machine, so leaving them "
        f"undeclared is no longer an honest gap: {became_measurable}. Harvest "
        f"their arg-taking flags into shell_flag_roles._VERB_FLAG_ROLES and "
        f"remove them from the exception set.")


def test_tar_is_the_only_verb_whose_flag_meaning_depends_on_its_mode():
    """`_VERBS_WITH_OWN_GRAMMAR` is an exception with a reason, so the reason is
    asserted rather than trusted: `tar -f` is the archive to READ under `-x` and
    the archive to WRITE under `-c`, which no static per-flag role can express.
    A verb added here without that property is being excused, not classified."""
    assert roles_mod._VERBS_WITH_OWN_GRAMMAR == frozenset({"tar"})
    assert verbs_mod._SHELL_ARCHIVE_VERBS == frozenset({"tar"}), (
        "the archive class moved; `_VERBS_WITH_OWN_GRAMMAR` was justified by it")
