"""Shell-token dequote -- §4.2: the DIFFERENTIAL SHELL ORACLE (seal tier).

THE PROPERTY THIS ANSWERS, WHICH §4.1 CANNOT
---------------------------------------------
`test_shell_token_dequote_property.py` proves our extraction is INTERNALLY
consistent under quoting. Consistency is not correctness: both sides of an
invariance can be equally wrong. This file asserts the thing that actually
matters --

    the location the analyser computes IS the location the shell operates on

-- and it checks it BY EXECUTION. This is not a reimplementation of bash's
grammar to compare against ours; the shell IS the definition (ADR-022: our code
is never its own oracle, and neither is a second model of it).

  * For WRITES: run the redirect for real and find where the file landed.
  * For READS: plant a nonce at the analyser's COMPUTED path and let `cat`'s
    exit status say whether the shell agrees about which file that is.

The read direction is the sharper of the two: if our computed path were wrong,
the nonce would be planted somewhere the shell never looks and `cat` would exit
non-zero. A test that merely asserted "cat succeeded" without planting at the
COMPUTED path would pass on any correct-looking path and prove nothing.

WHY IT IS SEAL-TIER AND NOT PER-COMMIT
---------------------------------------
It spawns real shells, so it is opt-in: set ``HYPERRELAY_SHELL_ORACLE=1``. §4.1
is the per-commit guard. Run 2026-08-01 with the variable set; counts are in the
slice handback.

The shell binary is resolved through ``shell_provider.get_bash_path`` -- the SAME
resolution ``bash_tool`` uses in production, so this measures the interpreter
that actually runs, not whichever bash happens to be first on PATH.
"""
from __future__ import annotations

import os
import subprocess
import sys
import uuid
from pathlib import Path

import pytest

_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from server.engine_rebuild.confinement.effects import resolve_effects

pytestmark = pytest.mark.skipif(
    os.environ.get("HYPERRELAY_SHELL_ORACLE") != "1",
    reason="seal-tier: spawns real shells; set HYPERRELAY_SHELL_ORACLE=1",
)


def _bash() -> str:
    from server.engine_rebuild.tools.shell_provider import get_bash_path
    try:
        return get_bash_path()
    except RuntimeError as exc:                     # pragma: no cover
        pytest.skip(f"no bash interpreter resolvable: {exc}")


def _run_bash(command: str, cwd: Path):
    return subprocess.run(
        [_bash(), "-c", command], cwd=str(cwd), shell=False,
        capture_output=True, text=True, timeout=60,
    )


@pytest.fixture
def sandbox(tmp_path):
    """A nonce sandbox. `sib` is a SIBLING of the working directory so the
    parent-ref productions have somewhere real to land."""
    root = tmp_path / f"dq-{uuid.uuid4().hex[:8]}"
    (root / "wd" / "sub").mkdir(parents=True)
    (root / "sib").mkdir()
    return root / "wd"


def _posix_cwd(wd: Path) -> str:
    out = _run_bash("pwd", wd)
    assert out.returncode == 0, out.stderr
    return out.stdout.strip()


# ----------------------------------------------------------------------
# The generator grammar (the same productions §4.1 uses, re-applied here so a
# new quoting form is added in ONE place conceptually and both tiers cover it)
# ----------------------------------------------------------------------

def _thirds(p: str):
    a = max(1, len(p) // 3)
    b = max(a + 1, (2 * len(p)) // 3)
    return p[:a], p[a:b], p[b:]


def _quotings(p: str) -> dict[str, str]:
    a, b, c = _thirds(p)
    idx = next((i for i, ch in enumerate(p) if ch.isalnum()), 0)
    return {
        "bare": p,
        "whole-double": f'"{p}"',
        "whole-single": f"'{p}'",
        "head-double": f'"{a}"{b}{c}',
        "tail-double": f'{a}{b}"{c}"',
        "middle-double": f'{a}"{b}"{c}',
        "adjacent-double": f'"{a}"{b}"{c}"',
        "adjacent-single": f"'{a}''{b}'{c}",
        "mixed-adjacency": f"'{a}'\"{b}\"{c}",
        "escape-one-char": p[:idx] + "\\" + p[idx:],
        "ansi-c": f"$'{p}'",
        "dollar-double": f'$"{p}"',
    }


def _drive_form(p: Path) -> str:
    """`C:\\a\\b` -> `/c/a/b`, the git-bash drive spelling that
    `effects._translate_posix_drive` exists to translate back.

    DELIBERATELY NOT `pwd`. Under pytest the sandbox lives beneath
    `%LOCALAPPDATA%\\Temp`, which git-bash reports through its `/tmp` MOUNT
    ALIAS -- and that alias is a path-translation question, not a quoting one.
    See `test_oracle_records_the_posix_mount_point_divergence` below, which
    measures that gap on purpose instead of letting it contaminate every row of
    the quoting oracle.
    """
    raw = str(p.resolve())
    drive, rest = raw[0], raw[2:].replace("\\", "/")
    return f"/{drive.lower()}{rest}"


def _targets(wd: Path) -> dict[str, str]:
    return {
        "filename-only": "f.txt",
        "relative-subdir": "sub/f.txt",
        "parent-ref": "../sib/f.txt",
        "absolute-drive-form": f"{_drive_form(wd)}/f.txt",
    }


def _cases(wd: Path):
    for tname, target in _targets(wd).items():
        for qname, spelling in _quotings(target).items():
            yield f"{tname}/{qname}", spelling


def _our_effect(wd: Path, command: str, cls: str):
    es = resolve_effects("bash", {"command": command}, str(wd))
    paths = [e.path for e in es.effects if e.effect_class == cls and e.source != "cwd"]
    return paths, es


# ----------------------------------------------------------------------
# WRITE: run the redirect, find where the byte actually landed
# ----------------------------------------------------------------------

def test_oracle_write_target_matches_where_the_shell_actually_writes(sandbox):
    mismatches, checked = [], 0
    for label, spelling in _cases(sandbox):
        nonce = uuid.uuid4().hex
        command = f"echo {nonce} > {spelling}"

        ours, _es = _our_effect(sandbox, command, "WRITE")
        proc = _run_bash(command, sandbox)
        if proc.returncode != 0:
            mismatches.append(f"{label}: the shell itself refused: {proc.stderr.strip()!r}")
            continue

        landed = [
            p for p in sandbox.parent.rglob("*")
            if p.is_file() and _safe_read(p).strip() == nonce
        ]
        checked += 1
        if len(landed) != 1:
            mismatches.append(f"{label}: expected exactly one landing site, found {landed}")
            continue
        theirs = str(landed[0].resolve())
        if ours != [theirs]:
            mismatches.append(f"{label}: shell wrote {theirs!r}; we computed {ours!r}")

    assert checked, "the generator produced no runnable cases -- an empty denominator is not a pass"
    assert not mismatches, "\n".join([f"{checked} cases executed"] + mismatches)


def _safe_read(p: Path) -> str:
    try:
        return p.read_text(encoding="utf-8", errors="replace")
    except OSError:                                  # pragma: no cover
        return ""


# ----------------------------------------------------------------------
# READ: plant the nonce at OUR computed path; let the shell arbitrate
# ----------------------------------------------------------------------

def test_oracle_read_target_matches_the_file_the_shell_opens(sandbox):
    mismatches, checked = [], 0
    for label, spelling in _cases(sandbox):
        command = f"cat {spelling}"
        ours, _es = _our_effect(sandbox, command, "READ")
        if len(ours) != 1:
            mismatches.append(f"{label}: expected one READ effect, got {ours}")
            continue

        nonce = uuid.uuid4().hex
        planted = Path(ours[0])
        planted.parent.mkdir(parents=True, exist_ok=True)
        planted.write_text(nonce, encoding="utf-8")
        try:
            proc = _run_bash(command, sandbox)
            checked += 1
            if proc.returncode != 0:
                mismatches.append(
                    f"{label}: we said the shell reads {ours[0]!r}, but the shell could "
                    f"not open it: {proc.stderr.strip()!r}"
                )
            elif proc.stdout.strip() != nonce:
                mismatches.append(
                    f"{label}: the shell opened a DIFFERENT file -- we said {ours[0]!r}, "
                    f"it returned {proc.stdout.strip()!r}"
                )
        finally:
            planted.unlink(missing_ok=True)

    assert checked, "the generator produced no runnable cases -- an empty denominator is not a pass"
    assert not mismatches, "\n".join([f"{checked} cases executed"] + mismatches)


# ----------------------------------------------------------------------
# Quote-REQUIRING content, executed rather than argued
# ----------------------------------------------------------------------

_EXACT_FORMS = [
    ("a b.txt", '"a b.txt"'),
    ("a b.txt", "'a b.txt'"),
    ("a b.txt", "a\\ b.txt"),
    ("it's.txt", "'it'\\''s.txt'"),
    ("a-b.txt", "$'a\\x2db.txt'"),        # ANSI-C \xHH branch
    ("AB.txt", "$'\\101\\102.txt'"),      # ANSI-C octal branch
    # ANSI-C SIMPLE-escape branch. Added 2026-08-01 after mutation M3 (disable
    # `_ANSI_C_SIMPLE`) was caught by the property tier but NOT here -- the two
    # forms above exercise only the hex and octal branches, so this tier claimed
    # ANSI-C coverage it did not have.
    ("it's.txt", "$'it\\'s.txt'"),
    ("abc.txt", '$"abc.txt"'),
    # The DENYLIST-EVASION datum, live-executed. Added 2026-08-01 closing the CQ
    # reviewer's F3: the property tier asserts `$'\x2e\x65\x6e\x76'` -> `.env`
    # from a HAND-TYPED expectation, and the two ANSI-C rows above exercise the
    # hex branch with a datum that is not security-relevant. So the one form
    # whose whole point is that it slips a credential filename past a naive
    # reader was never confirmed BY BASH. ADR-022: our own expectation is not
    # the oracle -- the shell is.
    (".env", "$'\\x2e\\x65\\x6e\\x76'"),
]


@pytest.mark.parametrize("datum,spelling", _EXACT_FORMS,
                         ids=[f"{i}" for i, _ in enumerate(_EXACT_FORMS)])
def test_oracle_quote_requiring_content_lands_on_the_generated_datum(sandbox, datum, spelling):
    """The shell must create exactly the generated datum, and we must have named
    exactly that file. Both halves asserted -- naming the right path while the
    shell created something else would otherwise pass silently."""
    nonce = uuid.uuid4().hex
    command = f"echo {nonce} > {spelling}"
    ours, _es = _our_effect(sandbox, command, "WRITE")

    proc = _run_bash(command, sandbox)
    assert proc.returncode == 0, proc.stderr
    expected = sandbox / datum
    assert expected.is_file(), f"the shell did not create {datum!r}; sandbox holds {os.listdir(sandbox)}"
    assert expected.read_text(encoding='utf-8').strip() == nonce
    assert ours == [str(expected.resolve())], f"we computed {ours!r}, the shell used {expected!r}"


# ----------------------------------------------------------------------
# The tilde asymmetry, executed -- the divergence named in the property file
# ----------------------------------------------------------------------

def test_oracle_we_no_longer_name_a_location_for_a_mount_shaped_path(sandbox):
    """REWRITTEN 2026-08-01 by the expansion / path-resolution slice. The dequote
    slice's `/tmp` tripwire was written REDDEN-WHEN-FIXED and this is the
    deliberate update it demanded.

    What it used to record: `/tmp` maps to `C:/Users/<user>/AppData/Local/Temp`
    in git-bash while `_canon` anchored `/tmp/x` to `C:\\tmp\\x`, so `cat
    /tmp/secret` was inspected at a file the shell never opens.

    ORACLE (ADR-022 -- never the new code): the ratified design ruling
    2026-08-01, Ruling 1(b) -- the class is "precisely the analyzer does not know
    the location", answered with "no invented path" plus an honest note, and
    "an unresolvable location is treated by every location-keyed deterministic
    decision as OUTSIDE-WORKSPACE".

    SO THIS ASSERTS THE HONEST OUTCOME, NOT A LOCATION. We deliberately do NOT
    assert that our path equals the shell's mount target: computing that is
    exactly what the ruling refuses to do, and a test demanding it would be
    demanding the rejected mount model. We refuse to predict what we refuse to
    compute. What is checkable is that we invented nothing.
    """
    probe = _run_bash("cd /tmp && pwd -W", sandbox)
    if probe.returncode != 0:
        pytest.skip("this shell exposes no /tmp mount to compare against")
    shell_tmp = Path(probe.stdout.strip())

    es = resolve_effects("bash", {"command": "cat /tmp/dq_mount_probe.txt"}, str(sandbox))
    paths = [e.path for e in es.effects if e.effect_class == "READ" and e.source != "cwd"]
    assert paths == ["/tmp/dq_mount_probe.txt"], (
        f"we should be naming the path AS WRITTEN, not resolving it; got {paths}"
    )

    # The old invented anchor is gone...
    assert paths[0] != str(Path("C:/tmp/dq_mount_probe.txt").resolve())
    # ...and we are still not claiming the shell's real mount target either.
    assert paths[0] != str(shell_tmp / "dq_mount_probe.txt")

    # The honesty channel carries the reason, and the fail-safe flag stays off
    # (plan §2.1: setting it would early-return at gate.py:188 and downgrade a
    # BLOCK to a clickable card).
    assert any("running shell" in n for n in es.notes), es.notes
    assert es.resolution_incomplete is False

    # And the divergence that motivated all of this is still REAL in the shell --
    # asserted so a future host where /tmp happens to be C:\tmp cannot make this
    # test look like it proved something it did not.
    assert shell_tmp != Path("C:/tmp"), (
        "on this host /tmp IS C:\\tmp, so the divergence is unobservable here -- "
        "this run proves nothing about it"
    )


def test_oracle_tilde_forms_land_where_bash_lands(sandbox):
    """THE TILDE ASSERTS EQUALITY (the mount asserts honesty). Tilde is grammar
    and fully decidable statically, so it gets an exact answer -- and the answer
    is checked against the shell's ACTUAL landing spot, by execution.

    Method: plant a nonce at the path WE computed and let the shell arbitrate.
    If our path were wrong the nonce would sit somewhere the shell never looks
    and `cat` would exit non-zero. Asserting merely that `cat` succeeded would
    pass on any correct-looking path and prove nothing.
    """
    user = Path.home().name
    # A UNIQUE leaf per run. The bare forms resolve into the developer's REAL
    # home directory, and this test plants a file there and deletes it again --
    # a fixed name would overwrite and then remove a pre-existing `~/dq_t.txt`.
    leaf = f"dq_t_{uuid.uuid4().hex[:10]}"
    forms = [
        f'"~/{leaf}.txt"',          # whole-quoted: literal
        f"'~/{leaf}.txt'",          # single-quoted: literal
        f'"~"/{leaf}.txt',          # only the tilde quoted: literal
        f"~/{leaf}.txt",            # bare: expands
        f'~/"{leaf} b.txt"',        # bare tilde, quoted remainder: expands
        f"~{user}/{leaf}.txt",      # ~user, bare: expands
        f'"~{user}/{leaf}.txt"',    # ~user, quoted: literal
        f"\\~/{leaf}.txt",          # escaped tilde: literal
    ]
    mismatches, checked = [], 0
    for spelling in forms:
        command = f"cat {spelling}"
        ours, _es = _our_effect(sandbox, command, "READ")
        if len(ours) != 1:
            mismatches.append(f"{spelling}: expected one READ effect, got {ours}")
            continue

        nonce = uuid.uuid4().hex
        planted = Path(ours[0])
        planted.parent.mkdir(parents=True, exist_ok=True)
        planted.write_text(nonce, encoding="utf-8")
        try:
            proc = _run_bash(command, sandbox)
            checked += 1
            if proc.returncode != 0:
                mismatches.append(
                    f"{spelling}: we said the shell reads {ours[0]!r}, but the shell "
                    f"could not open it: {proc.stderr.strip()!r}"
                )
            elif proc.stdout.strip() != nonce:
                mismatches.append(
                    f"{spelling}: the shell opened a DIFFERENT file -- we said "
                    f"{ours[0]!r}, it returned {proc.stdout.strip()!r}"
                )
        finally:
            planted.unlink(missing_ok=True)

    assert checked, "no runnable cases -- an empty denominator is not a pass"
    assert not mismatches, "\n".join([f"{checked} tilde forms executed"] + mismatches)


def test_oracle_quoted_and_bare_tilde_really_are_different_to_bash(sandbox):
    """The discriminator for the test above. If bash stopped distinguishing the
    two spellings, every row there would pass for the wrong reason."""
    bare = _run_bash("echo ~/dq_probe.txt", sandbox)
    quoted = _run_bash('echo "~/dq_probe.txt"', sandbox)
    assert bare.stdout.strip() != quoted.stdout.strip(), (
        "bash no longer distinguishes quoted from bare tilde -- every equality "
        "row in test_oracle_tilde_forms_land_where_bash_lands is now vacuous"
    )
    assert quoted.stdout.strip() == "~/dq_probe.txt"


def test_oracle_a_mount_shaped_write_is_not_executed_blind(sandbox):
    """The mount direction's WRITE half, asserted as HONESTY rather than as a
    location. A mount-shaped redirect target must be named as written and carry
    the note -- we make no claim about where the shell would put it, which is the
    whole point of the ruling."""
    es = resolve_effects("bash", {"command": "echo hi > /tmp/dq_mount_w.txt"}, str(sandbox))
    writes = [e.path for e in es.effects if e.effect_class == "WRITE"]
    assert writes == ["/tmp/dq_mount_w.txt"], writes
    assert any("running shell" in n for n in es.notes), es.notes
