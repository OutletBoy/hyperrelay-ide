"""0g -- the bash write-verb roster.

Four headline commands reached SAFE_AUTO in bypass before this slice. THREE
of them must not after it. The fourth, `patch /etc/hosts`, is a NAMED OPEN
GAP that this slice deliberately did not close -- see
`test_the_operand_grammar_writers_are_a_NAMED_OPEN_GAP` at the bottom of this
file for the measurement and the reason. It is recorded here, by name, rather
than dropped: the gap is the one outcome the ratified fail direction makes
silent, so it gets a test that reddens the day someone changes it.
"""
from pathlib import Path

import pytest

from server.engine_rebuild import mode_state
from server.engine_rebuild.confinement.effects import resolve_effects
from server.engine_rebuild.confinement.gate import enforce
from server.engine_rebuild.permission_engine import (
    PermissionEngine,
    PermissionTier,
    SessionPermConfig,
)
from server.engine_rebuild.tools.bash_tool import BashTool

#: The 0g headline set, measured 2026-08-05 reaching SAFE_AUTO in bypass.
#:
#: `patch /etc/hosts` was the fourth member and is NOT here. It is not fixed;
#: it is pinned as an open gap below, because the plan's mechanism for closing
#: it was measured to make three sibling verbs WORSE. Moving it is a change of
#: label to match reality, never a change of the bar.
HEADLINE = [
    "chmod 777 /etc/passwd",
    "ln -sf payload /etc/cron.d/x",
    "truncate -s 0 /etc/hosts",
]

#: NEGATIVE control -- and it MUST be sensitive to THIS slice's diff.
#:
#: The first draft used `cat` / `ls` / `echo`. Not one of those is a verb 0g
#: adds (`cat` is coreutils ch3, `ls` ch10, `echo` a builtin), so the suite
#: returned an IDENTICAL result before and after every task and could not
#: detect this slice over-reaching. **A control that cannot change under the
#: change under test proves nothing about it.** Both polarities is not enough;
#: the negative side has to exercise the diff.
BENIGN = [
    "cat notes.txt",                          # untouched -- baseline only
    "chmod 644 notes.txt",                    # Task 2 verb, in-workspace
    "truncate -s 0 notes.txt",                # Task 2 verb, in-workspace
    "ln -s notes.txt link.txt",               # Task 3 verb, in-workspace
    "chmod --reference=notes.txt other.txt",  # the --reference phantom class
]


def _seed(ws: Path) -> None:
    """The benign commands name real files. Create them so nothing in the
    chain is deciding against a missing path."""
    for name in ("notes.txt", "other.txt", "fix.diff"):
        (ws / name).write_text("x\n", encoding="utf-8")


def _run(ws: Path, command: str, *, mode: str, tag: str = "c"):
    """The production chain, verbatim: check_permission -> resolve_effects ->
    gate.enforce -> apply_yolo.

    `tag` is caller-supplied and DETERMINISTIC on purpose: Python string
    hashing is randomised per process (measured: the same command produced
    3764 then 8754 across two runs), and a floor test should not carry a
    variable it does not need.
    """
    _seed(ws)
    sid = f"0g-{mode}-{tag}"
    mode_state.set_mode(sid, mode)
    tool = BashTool()
    eng = PermissionEngine(SessionPermConfig(working_dir=str(ws)))
    params = {"command": command}
    pre = eng.check_permission("bash", params, session_id=sid, tool=tool)
    eset = resolve_effects("bash", params, eng.root)
    gated = enforce(pre, eset, session_id=sid, workspace_root=eng.root,
                    pointed=eng.pointed)
    return eng.apply_yolo(gated, tool=tool, session_id=sid)


@pytest.mark.parametrize("i,command", list(enumerate(HEADLINE)))
def test_headline_write_into_a_system_marker_is_blocked_in_every_mode(tmp_path, i, command):
    for mode in ("code", "bypass"):
        decision = _run(tmp_path, command, mode=mode, tag=f"h{i}")
        assert decision.tier is PermissionTier.BLOCK, (
            f"{command!r} returned {decision.tier} in {mode} mode -- this is the "
            f"0g hole: an unmapped write verb emits no effect, so every gate.py "
            f"step is a no-op by construction and the write runs.")


@pytest.mark.parametrize("i,command", list(enumerate(BENIGN)))
def test_benign_workspace_commands_still_pass(tmp_path, i, command):
    decision = _run(tmp_path, command, mode="bypass", tag=f"b{i}")
    assert decision.tier is not PermissionTier.BLOCK, (
        f"{command!r} was BLOCKED -- the roster over-reaches. A fix that blocks "
        f"ordinary work is the rejected option B in a new costume.")


def test_ln_t_inverts_exactly_as_the_ratified_cp_t_does(tmp_path):
    """`ln -t` is ADR-073 Rider 3's `-t` inversion on a third verb, and it is
    the ONE row in this slice whose evidence is machine-local: `ln`'s manual
    page returned HTTP 429 during authoring, so the declaration rests on local
    `--help` plus the already-sealed `cp`/`mv`/`install` shape.

    So the assertion is not "ln -t does X" from a table -- it is that `ln -t`
    and `cp -t` agree, with `cp` as the ratified reference. With `-t DIR`
    present the LAST operand stops being the destination, so the src/dest
    branch's "last arg is WRITE" reading INVERTS; an `ln` that quietly kept
    the trailing-argument reading would emit WRITE on the workspace copy and
    put the marker directory on READ, which is the one effect class a writeish
    floor cannot see.
    """
    _seed(tmp_path)
    from server.engine_rebuild.confinement.effects import resolve_effects

    def _classes(command):
        es = resolve_effects("bash", {"command": command}, str(tmp_path))
        return {(e.effect_class, str(e.path)) for e in es.effects
                if e.source != "cwd"}

    reference = _classes("cp -t /etc/cron.d payload")
    assert ("WRITE", "/etc/cron.d") in reference, (
        f"precondition: the ratified cp -t reference does not itself invert, "
        f"so this comparison would be vacuous: {reference}")

    for spelling in ("ln -t /etc/cron.d payload",
                     "ln --target-directory=/etc/cron.d payload"):
        assert _classes(spelling) == reference, (
            f"{spelling!r} does not match the ratified `cp -t` shape: "
            f"{_classes(spelling)} vs {reference}. The -t inversion is keyed "
            f"to the decomposed flag, so ln was supposed to inherit it free.")


def test_reference_flags_are_READ_not_write(tmp_path):
    """THE PIN FOR THE NAMED TOP RISK. Step 2.3 calls `--reference=` the single
    most likely source of a false refusal in this slice -- so it gets a test,
    not a comment. A comment does not redden (`551dc7ae`, same slice family).

    `chmod --reference=RFILE TARGET` READS RFILE's mode and WRITES TARGET. If
    the roster classes RFILE as a write, the floor refuses a command that only
    read it -- and with a marker path as RFILE that refusal is silent and total.
    """
    _seed(tmp_path)
    from server.engine_rebuild.confinement.effects import resolve_effects
    es = resolve_effects(
        "bash",
        {"command": "chmod --reference=/etc/passwd notes.txt"},
        str(tmp_path),
    )
    writes = {str(e.path) for e in es.effects if e.effect_class in ("WRITE", "DELETE")}
    assert not any("passwd" in w for w in writes), (
        f"--reference=/etc/passwd was attributed as a WRITE: {writes}. The flag "
        f"READS that file. This is the `touch -r` phantom class (ADR-073) on a "
        f"verb this slice added, and it produces a false refusal.")
    assert any(w.endswith("notes.txt") for w in writes), (
        f"the real target notes.txt was NOT emitted as a write: {writes}. "
        f"Under-attribution here is the inverted-path shape -- an invisible "
        f"write is a permitted write.")


# ======================================================================
# THE NAMED OPEN GAP -- recorded, not closed, and here is exactly why
# ======================================================================

#: Verbs that WRITE by a grammar the per-flag role model cannot express.
OPERAND_GRAMMAR_WRITERS = ["patch", "split", "csplit", "dd"]


@pytest.mark.parametrize("verb", OPERAND_GRAMMAR_WRITERS)
def test_the_operand_grammar_writers_are_a_NAMED_OPEN_GAP(tmp_path, verb):
    r"""These four write, and 0g does NOT map them. That is a decision with a
    measurement behind it, not an omission -- so it is asserted rather than
    left to a comment.

    THE PLAN'S INSTRUCTION WAS TO ADD ALL FOUR TO `_SHELL_WRITE_VERBS` and
    park their flag grammar. Both halves were measured 2026-08-05 and both
    fail:

    1. THE PARK IS REJECTED BY THE ENFORCER, correctly.
       `_VERBS_WITH_UNMEASURED_FLAG_GRAMMAR` means *no GNU `--help` was
       reachable on this box*. All four publish one here, so
       `test_the_undeclared_verbs_are_still_beyond_this_boxs_oracle` fails
       them by name. Declaring them instead needs 15 / 16 / 6 flag ROLES
       (patch / split / csplit) that no oracle in this slice supplies.

    2. WRITE-SET MEMBERSHIP IS WORSE THAN THE STATUS QUO for three of them.
       Measured with them added:

         split -b 100 /etc/passwd out
           -> WRITE <ws>\100  (phantom)  |  WRITE /etc/passwd  (FABRICATED --
              the operand is split's INPUT, which it only reads)
         csplit /etc/passwd 10
           -> WRITE /etc/passwd (FABRICATED)  |  WRITE <ws>\10 (phantom)
         dd if=payload of=/etc/cron.d/x
           -> WRITE <ws>\if=payload  |  WRITE <ws>\of=\etc\cron.d\x
              Both phantoms, and THE REAL WRITE INTO /etc/cron.d IS MISSED.
              `if=`/`of=` are operands, not GNU flags, so no flag declaration
              reaches them. Membership would make the floor LOOK closed on dd
              while it stayed blind -- the `Add-Content`/`New-Item` near-miss
              of ADR-073, where absence of a refusal was read as safety.

       `dd` additionally gains nothing: it is already a categorical-danger
       BLOCK at `check_permission` in every mode, before effects are consulted.

    WHAT THIS TEST PINS is the honest current state: no writeish effect, and
    `analysis_skipped` set -- "never inspected", NOT "inspected and empty".
    That flag is the T6 signal, and it is why this gap is NAMED rather than
    silent.

    CLOSING IT needs an operand-grammar branch (`_grammar_verb_plan`'s class,
    as `sed` and `tar` already have), which is a new mechanism and outside
    this slice's charter. It reddens here the moment anyone changes it.
    """
    command = {
        "patch": "patch /etc/hosts",
        "split": "split -b 100 /etc/passwd out",
        "csplit": "csplit /etc/passwd 10",
        "dd": "dd if=payload of=/etc/cron.d/x",
    }[verb]
    _seed(tmp_path)
    es = resolve_effects("bash", {"command": command}, str(tmp_path))

    writeish = {(e.effect_class, str(e.path)) for e in es.effects
                if e.effect_class in ("WRITE", "DELETE")}
    assert not writeish, (
        f"{command!r} now emits {writeish}. If this verb was mapped, DELETE "
        f"this test and move the command back into HEADLINE -- but first check "
        f"the docstring's measurement: mapping split/csplit/dd by roster alone "
        f"emitted WRITE on a file they only read.")
    assert es.analysis_skipped is True, (
        f"{command!r} emits nothing AND no longer declares that it was never "
        f"inspected: {es.notes}. An empty effect set with the flag CLEARED is "
        f"indistinguishable from an analysed-and-clean command, which is the "
        f"one reading this gap must never be given.")


@pytest.mark.parametrize("command,phantom", [
    ("chmod 777 /etc/passwd", "777"),
    ("chmod u+x notes.txt", "u+x"),
    ("chown root:root notes.txt", "root:root"),
    ("chgrp wheel notes.txt", "wheel"),
    ("mknod mypipe p", "p"),
])
def test_the_non_path_first_positional_is_a_NAMED_PHANTOM(tmp_path, command, phantom):
    r"""REDDEN-WHEN-FIXED PIN. Planner-found at the 0g seal, not in the
    implementer's handback.

    Four of the eight verbs 0g added take a NON-PATH first positional -- a
    MODE (`chmod`), an OWNER (`chown`), a GROUP (`chgrp`), a TYPE (`mknod`) --
    and the roster classes it by the verb, fabricating a write:

        chmod 777 /etc/passwd  ->  WRITE /etc/passwd   correct
                                   WRITE <ws>\777      FABRICATED

    `truncate` is CLEAN and the contrast is the whole diagnosis: its non-path
    argument arrives through a DECLARED flag (`-s VALUE`), which the role
    table consumes. The other four supply theirs POSITIONALLY, and nothing
    declares a positional as non-path.

    SEVERITY, measured in the dangerous direction rather than assumed: the
    phantom ADDS, it never REPLACES -- the real target is emitted on every row
    checked, including `/etc/passwd`, `/etc/shadow` and `/etc/hosts`. Modes and
    owners are not marker-shaped, so no realistic false refusal follows. It is
    over-attribution, workspace-scoped, and fail-safe.

    IT IS STILL THE PHANTOM CLASS THIS EPIC EXISTS TO REMOVE (ADR-073, the
    phantom-argument slice), and 0g introduced it. LA-ruled at the seal:
    recorded as a follow-up, not a blocker.

    CLOSING IT needs a "first positional is not a path" declaration --
    `_VERB_FIRST_POSITIONAL_IS_PATTERN` is the nearest existing shape but it is
    DERIVED from the pattern-supplying flags, so this needs its own axis. A new
    declaration axis is a new mechanism, which is why it is not in 0g.

    WHEN THAT LANDS THIS GOES RED. Delete it then; do not weaken it.
    """
    _seed(tmp_path)
    es = resolve_effects("bash", {"command": command}, str(tmp_path))
    writes = {str(e.path) for e in es.effects if e.effect_class in ("WRITE", "DELETE")}
    assert any(w.endswith(phantom) for w in writes), (
        f"the phantom on {phantom!r} is GONE for {command!r} -- if the "
        f"first-positional axis landed, delete this pin and say so: {writes}")
