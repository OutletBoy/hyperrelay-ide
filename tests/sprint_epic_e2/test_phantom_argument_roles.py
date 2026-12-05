"""The phantom-argument fix -- a captured token's ROLE, and a PATH's DIRECTION.

WHAT THIS PINS
--------------
Every token the shell resolver would emit as a path carries one of four roles
(ruling packet §2, LA-ratified 2026-08-02):

    PATH-WRITE   capture as the verb's writeish class
    PATH-READ    capture as READ **even on a write verb**
    PATTERN      never capture
    VALUE        never capture

`takes_arg` answers *does this flag consume a token*; it never answers *is that
token a path*. And PATH alone is not enough either: `touch -r`'s value genuinely
IS a path, so it is captured -- and then inherits the VERB's class, which is how
a command that only reads a timestamp came to be refused as a write.

WHAT IT DOES **NOT** PIN, stated so a green run cannot be over-read
------------------------------------------------------------------
* The floor is untouched. This slice changes what REACHES `gate.py`; the
  verdict logic there is out of territory and unmodified.
* The fail direction is an UNDERCLAIM, ratified: a flag we have not classified
  stops fabricating, and the cost is that a genuinely path-valued flag we have
  not DECLARED is missed. That trade ships with its enforcer --
  `test_flag_role_coverage_enforcer.py` -- because absence is what the fail
  direction makes silent. See that file, not this one, for the coverage guard.
* PowerShell is NOT covered. The GNU decomposition is gated to the bash walk
  (`Get-Alias cp` is `Copy-Item`: one spelling, two grammars). The measured PS
  shape is pinned as a KNOWN GAP at the bottom of this file.

ORACLE PROVENANCE (ADR-022 -- current code is never its own oracle)
--------------------------------------------------------------------
Every expectation below is derived from the real tool, by EXECUTION and by its
own `--help`, on 2026-08-02 under git-bash. Never from our code, never from the
ruling packet's tables (which are measurements of the DEFECT, not a roster).

    $ grep -e foo f.txt        -> hello foo world     f.txt WAS searched
    $ grep -f pats.txt f.txt   -> hello foo world     f.txt WAS searched
    $ grep foo f.txt           -> hello foo world
    $ touch -r ref.txt made.txt
      stat ref.txt before == stat ref.txt after       the reference is READ only
    $ touch --reference ref.txt made2.txt             -> created (DETACHED long)
    $ sort -o out.txt f.txt    -> out.txt written
    $ grep -C foo f.txt        -> "invalid context length argument"  (-C ate foo)
    $ sort -C f.txt            -> rc=0, f.txt checked (-C ate nothing)

    grep --help:  -e, --regexp=PATTERN  use PATTERN for matching
                  -f, --file=FILE       obtain PATTERN from FILE
    touch --help: -r, --reference=FILE  use this file's times instead of ...
    sort --help:  -o, --output=FILE     write result to FILE instead of stdout
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from server.engine_rebuild import mode_state
from server.engine_rebuild.confinement import grant_singleton
from server.engine_rebuild.confinement import shell_flag_roles as roles_mod
from server.engine_rebuild.confinement import shell_verb_effects as verbs_mod
from server.engine_rebuild.confinement.effects import resolve_effects
from server.engine_rebuild.confinement.gate import enforce
from server.engine_rebuild.confinement.security_settings import (
    SECURITY_SETTINGS_FILENAME,
)
from server.engine_rebuild.permission_engine import (
    DANGEROUS_PATTERNS,
    PermissionEngine,
    PermissionTier,
    SessionPermConfig,
)
from server.engine_rebuild.bash_parser.walker import (
    has_dangerous_pattern,
    parse_bash_command,
)
from server.engine_rebuild.tools.bash_tool import BashTool

_MODES = ("chat", "code", "auto", "bypass")


@pytest.fixture(autouse=True)
def _fresh_grant_store():
    grant_singleton._reset_for_tests()
    yield
    grant_singleton._reset_for_tests()


@pytest.fixture
def ws(tmp_path):
    root = tmp_path / "ws"
    root.mkdir()
    return root


@pytest.fixture
def relay(tmp_path, monkeypatch):
    rd = tmp_path / "relay"
    rd.mkdir()
    monkeypatch.setattr("server.routes.shared_state.state.relay_dir", str(rd),
                        raising=False)
    return rd


def _set_knob(relay: Path, **flags) -> None:
    (relay / SECURITY_SETTINGS_FILENAME).write_text(json.dumps(flags), encoding="utf-8")


def _effects(ws: Path, command: str, *, tool: str = "bash"):
    """(effect_class, path) for every non-cwd effect, through the PRODUCTION
    ENTRY POINT.

    `resolve_effects` and never an inner helper: the entry point supplies every
    production kwarg by construction (`posix_shell=True` on the bash branch,
    `powershell=True` on the PS branch), and a probe that omits one measures a
    branch production never takes.
    """
    es = resolve_effects(tool, {"command": command}, str(ws))
    return [(e.effect_class, e.path) for e in es.effects if e.source != "cwd"]


def _run(ws: Path, command: str, *, mode: str, session: str = "ph"):
    """The production chain verbatim: check_permission -> resolve_effects ->
    gate.enforce -> apply_yolo (`tool_dispatcher.py:380-407`)."""
    sid = f"{session}-{mode}"
    mode_state.set_mode(sid, mode)
    tool = BashTool()
    eng = PermissionEngine(SessionPermConfig(working_dir=str(ws)))
    params = {"command": command}
    pre = eng.check_permission("bash", params, session_id=sid, tool=tool)
    eset = resolve_effects("bash", params, eng.root)
    gated = enforce(pre, eset, session_id=sid, workspace_root=eng.root,
                    pointed=eng.pointed)
    return eng.apply_yolo(gated, tool=tool, session_id=sid)


def _is_dangerous(command: str) -> bool:
    return has_dangerous_pattern(parse_bash_command(command), DANGEROUS_PATTERNS)


# ======================================================================
# T4a -- THE LIVE FALSE BLOCK. Observed RED at HEAD with NO mutation.
# ======================================================================

def test_t4a_a_touch_reference_path_is_READ_not_a_write(ws):
    """`touch -r FILE` reads FILE's timestamps and writes only its operands.

    Oracled in both directions: `touch --help` reads *"-r, --reference=FILE use
    this file's times instead of current time"*, and executing
    `touch -r ref.txt made.txt` left `ref.txt`'s mtime AND size byte-identical
    while creating `made.txt`.

    At HEAD this emitted **WRITE /etc/passwd**, and 0d's writeish marker floor
    duly refused a command that reads a timestamp. The floor is right; the
    effect attribution was wrong.
    """
    effs = _effects(ws, "touch -r /etc/passwd newfile")
    assert ("READ", "/etc/passwd") in effs, effs
    assert not any(p == "/etc/passwd" and c != "READ" for c, p in effs), effs
    assert any(c == "WRITE" and p.endswith("newfile") for c, p in effs), effs


@pytest.mark.parametrize("command", [
    "touch -r /etc/passwd newfile",
    "touch --reference=/etc/passwd newfile",
    "touch --reference /etc/passwd newfile",
])
def test_t4a_every_documented_spelling_of_the_reference_flag(ws, command):
    """THE SIBLING CLASS, not the named instance. The role is declared once for
    the flag; all three spellings the tool documents inherit it.

    The DETACHED long form is not decoration -- measured, `touch --reference
    ref.txt made2.txt` really creates `made2.txt`, and at HEAD it fabricated the
    same WRITE the short form did.
    """
    effs = _effects(ws, command)
    assert ("READ", "/etc/passwd") in effs, effs
    assert ("WRITE", "/etc/passwd") not in effs, effs


@pytest.mark.parametrize("mode", _MODES)
def test_t4a_the_command_0d_refuses_today_is_no_longer_refused(ws, relay, mode):
    """The user-facing witness, end-to-end, BY NAME. ADR-073's POST-SEAL entry
    records this refusal as deliberate-until-this-slice; the slice's job is to
    end it."""
    _set_knob(relay, out_of_workspace_write_block=False, read_confinement=False)
    d = _run(ws, "touch -r /etc/passwd newfile", mode=mode)
    assert d.tier is not PermissionTier.BLOCK, f"{mode}: still refused ({d.reason})"


def test_t4a_the_witness_is_not_riding_the_categorical_danger_floor(ws):
    """A criterion satisfiable for an unrelated reason cannot witness this fix."""
    assert _is_dangerous("rm -rf /etc/passwd") is True, (
        "precondition: the danger classifier must fire on something, or this "
        "control is vacuous")
    assert _is_dangerous("touch -r /etc/passwd newfile") is False


# ======================================================================
# T3 -- PATTERN tokens stop emitting, and the positional rule is CONDITIONAL
# ======================================================================

def test_t3_the_gating_row_stops_naming_a_path_the_user_never_typed(ws):
    """`grep -r "/etc/passwd" .` reads nothing outside the workspace. The first
    bare positional is the PATTERN (no pattern-supplying flag is present), and
    emitting it as a READ is the false positive that gates the READ-half
    decision."""
    effs = _effects(ws, 'grep -r "/etc/passwd" .')
    assert not any(p == "/etc/passwd" for _c, p in effs), effs
    assert any(c == "READ" and p.endswith("ws") for c, p in effs), effs


@pytest.mark.parametrize("command,phantom", [
    ('grep -r "/etc/passwd" .', "/etc/passwd"),
    ("grep -rn /usr/local src/", "/usr/local"),
    ("grep /etc/hosts notes.txt", "/etc/hosts"),
    ("grep foo f.txt", "foo"),
    ("grep -c pattern f.txt", "pattern"),
    ("grep -e /etc/passwd f.txt", "/etc/passwd"),
    ("grep -m 5 pattern f.txt", "pattern"),
])
def test_t3_a_pattern_is_never_captured_as_a_path(ws, command, phantom):
    effs = _effects(ws, command)
    assert not any(p == phantom or p.endswith("\\" + phantom) or p.endswith("/" + phantom)
                   for _c, p in effs), (command, effs)


@pytest.mark.parametrize("command", [
    "grep -e foo f.txt",
    "grep --regexp=foo f.txt",
    "grep --regexp foo f.txt",
    "grep -f pats.txt f.txt",
    "grep --file=pats.txt f.txt",
    "grep -e foo -e bar f.txt",
])
def test_t3_with_a_pattern_supplying_flag_every_positional_is_still_a_FILE(ws, command):
    """THE CONDITIONAL HALF, and it is the half a naive rule gets wrong.

    `grep`'s first bare positional is the pattern ONLY when nothing else
    supplied one. Oracled by EXECUTION, not by `--help` alone: `grep -e foo
    f.txt` prints `hello foo world`, so `f.txt` really was searched. An
    unconditional positional rule would classify a real file as PATTERN and
    silently DROP the read -- and the ratified fail direction makes exactly that
    kind of loss invisible, because the coverage enforcer fails on ABSENCE FROM
    THE ROSTER, never on a WRONG ROLE assigned to a token that is in it.
    """
    effs = _effects(ws, command)
    assert any(c == "READ" and p.endswith("f.txt") for c, p in effs), (command, effs)


def test_t3_the_pattern_supplying_class_is_shared_with_sed(ws):
    """DERIVED, not special-cased for grep. `sed` has the identical grammar --
    `-e SCRIPT` / `-f SCRIPT-FILE` free the first positional to be a file -- and
    the two verbs read the SAME declaration, so neither can drift from it.

    `sed --help`: *"-e script, --expression=script"* / *"-f script-file,
    --file=script-file"*.
    """
    assert set(roles_mod._VERB_PATTERN_SUPPLYING_FLAGS) == {"grep", "sed"}, (
        roles_mod._VERB_PATTERN_SUPPLYING_FLAGS)
    # the DETACHED long form -- at HEAD `s/a/b/` fell through as an operand and
    # was resolved as a workspace path.
    effs = _effects(ws, "sed --expression s/a/b/ notes.txt")
    assert not any(p.endswith("s/a/b/") or p.endswith("b") for _c, p in effs), effs
    assert any(c == "READ" and p.endswith("notes.txt") for c, p in effs), effs


@pytest.mark.parametrize("mode", _MODES)
def test_t3_the_gating_row_end_to_end_is_not_refused(ws, relay, mode):
    """Under the read floor this decision gates, a fabricated marker READ would
    refuse a workspace-only search. Driven end-to-end with read confinement ON,
    which is the posture the deferred READ decision would ship."""
    _set_knob(relay, out_of_workspace_write_block=False, read_confinement=True)
    d = _run(ws, 'grep -r "/etc/passwd" .', mode=mode)
    assert d.tier is not PermissionTier.BLOCK, f"{mode}: {d.reason}"


# ======================================================================
# T2 -- VALUE flags stop emitting
# ======================================================================

@pytest.mark.parametrize("command,phantom", [
    ("tail -n 5 notes.txt", "5"),
    ("head -n 100 notes.txt", "100"),
    ("sort -t : -k1 data.csv", ":"),
    ("uniq -f 2 notes.txt", "2"),
    ("od -N 16 notes.txt", "16"),
    ("grep -A 3 pattern f.txt", "3"),
])
def test_t2_a_flag_value_that_is_not_a_path_is_never_captured(ws, command, phantom):
    effs = _effects(ws, command)
    assert not any(p.endswith("\\" + phantom) for _c, p in effs), (command, effs)


@pytest.mark.parametrize("command", [
    "tail -n 5 notes.txt",
    "head -n 100 notes.txt",
    "sort -t : -k1 data.csv",
    "sort -t: -k1 data.csv",
    "uniq -f 2 notes.txt",
])
def test_t2_the_real_operand_still_emits(ws, command):
    """The other direction. Dropping the value must not drop the file, and
    `sort -t:` is the CONTROL: the attached form was already clean at HEAD, so
    it must be clean after."""
    effs = _effects(ws, command)
    assert any(c == "READ" and (p.endswith("notes.txt") or p.endswith("data.csv"))
               for c, p in effs), (command, effs)


# ======================================================================
# T4 -- PATH flags keep emitting, WITH THE RIGHT DIRECTION
# ======================================================================

@pytest.mark.parametrize("command,expected", [
    ("cp -t /etc a.conf", ("WRITE", "/etc")),
    ("install -t /usr/bin tool", ("WRITE", "/usr/bin")),
    ("tar -C /etc -xf p.tar", ("WRITE", "/etc")),
    ("grep -f /etc/passwd f.txt", ("READ", "/etc/passwd")),
    ("grep --exclude-from=/etc/passwd foo src/", ("READ", "/etc/passwd")),
    ("sort --files0-from=/etc/passwd", ("READ", "/etc/passwd")),
])
def test_t4_a_path_valued_flag_keeps_emitting_in_its_own_direction(ws, command, expected):
    """THE REGRESSION GUARD FOR THE WHOLE SLICE. A fix worded *"stop capturing
    flag values as paths"* converts these correct effects into MISSED ones --
    a silent loss on the read side, in the work whose purpose is the read side.
    """
    assert expected in _effects(ws, command), (command, _effects(ws, command))


def test_t4_the_guard_reddens_under_the_naive_flag_values_are_never_paths_mutant(ws, monkeypatch):
    """The mutant the guard above exists to catch, run in-suite rather than
    described. Demote every PATH role to VALUE -- the naive fix -- and the
    correct reads must disappear. A guard never seen red proves nothing.
    """
    mutant = {
        verb: {flag: (roles_mod.VALUE if role in roles_mod.PATH_ROLES else role)
               for flag, role in flags.items()}
        for verb, flags in roles_mod._VERB_FLAG_ROLES.items()
    }
    monkeypatch.setattr(roles_mod, "_VERB_FLAG_ROLES", mutant)
    assert ("READ", "/etc/passwd") not in _effects(ws, "grep -f /etc/passwd f.txt"), (
        "the mutant did not change the outcome, so the guard is anchored on "
        "something other than the role map")
    assert ("READ", "/etc/passwd") not in _effects(ws, "touch -r /etc/passwd newfile")


@pytest.mark.parametrize("mode", _MODES)
@pytest.mark.parametrize("command", [
    "cp -t /etc a.conf",
    "install -t /usr/bin tool",
    "mv -t /usr/bin tool",
    "tee -a /etc/hosts",
    "touch /etc/newfile.conf",
    "rm /etc/hosts",
])
def test_t4_the_sealed_marker_floor_rows_still_block(ws, relay, mode, command):
    """0d's floor is untouched by this slice, and the way to prove it is to
    drive its own witness rows through the changed resolver."""
    _set_knob(relay, out_of_workspace_write_block=False, read_confinement=False)
    d = _run(ws, command, mode=mode)
    assert d.tier is PermissionTier.BLOCK, f"{mode}: got {d.tier} ({d.reason})"


def test_t4_an_output_flag_is_a_WRITE_even_on_a_read_verb(ws):
    """The DIRECTION axis from the other side. `sort` is a read verb, but
    `sort --help` reads *"-o, --output=FILE write result to FILE instead of
    standard output"* and executing `sort -o out.txt f.txt` really wrote
    out.txt. At HEAD this emitted READ."""
    effs = _effects(ws, "sort -o out.txt in.txt")
    assert any(c == "WRITE" and p.endswith("out.txt") for c, p in effs), effs
    assert any(c == "READ" and p.endswith("in.txt") for c, p in effs), effs


# ======================================================================
# The controls -- ordinary commands are unchanged
# ======================================================================

@pytest.mark.parametrize("command,cls,leaf", [
    ("cat notes.txt", "READ", "notes.txt"),
    ("wc -l notes.txt", "READ", "notes.txt"),
    ("rm -f notes.txt", "DELETE", "notes.txt"),
    ("touch newfile.txt", "WRITE", "newfile.txt"),
    ("tail -f notes.txt", "READ", "notes.txt"),
    ("grep -i foo notes.txt", "READ", "notes.txt"),
    ("cp a.txt b.txt", "WRITE", "b.txt"),
])
def test_ordinary_commands_keep_their_effects(ws, command, cls, leaf):
    """`tail -f` is the one that would bite: its long form documents an OPTIONAL
    argument (`--follow[={name|descriptor}]`), so treating the short `-f` as
    mandatory would eat `notes.txt` and lose a real read."""
    effs = _effects(ws, command)
    assert any(c == cls and p.endswith(leaf) for c, p in effs), (command, effs)


# ======================================================================
# T6 -- POWERSHELL: the same shape EXISTS and is deliberately NOT closed here
# ======================================================================

@pytest.mark.parametrize("command,phantom", [
    ("Get-Content -TotalCount 5 x.txt", "5"),
])
def test_t6_the_powershell_funnel_has_the_same_shape_KNOWN_GAP(ws, command, phantom):
    """REDDEN-WHEN-FIXED PIN -- NARROWED BY THE SLICE THAT LANDED, NOT WEAKENED.

    Measured 2026-08-02 through `resolve_effects("powershell", ...)`: the PS
    walk fabricated `<ws>\\5` from `-TotalCount 5` and `<ws>\\hello` from
    `-Value hello` -- the identical phantom-argument shape this slice closes for
    bash.

    THE `-Value hello` CASE IS CLOSED and its parametrisation is deleted, as
    this docstring instructed. The PS parameter-roles slice landed
    `shell_ps_grammar._PS_FILE_CMDLET_PARAMS`: a per-cmdlet `Get-Command`
    roster, with its own ADR-072 enforcer, that consumes `-Value`'s operand and
    drops it instead of resolving it as a path. Re-measured at that commit,
    `Set-Content -Path out.txt -Value hello` emits exactly one effect, the
    genuine `WRITE <ws>\\out.txt`.

    THE `-TotalCount 5` CASE SURVIVES, AND DELETING IT WOULD DESTROY THE
    EVIDENCE IT CARRIES. The roster's input set is the WRITE/DELETE verb axis
    (`shell_ps_verbs`), so a READ cmdlet has no roster, and a cmdlet with no
    roster keeps the prior behaviour -- every path-shaped token takes the verb's
    class. `Get-Content` is that case: `-TotalCount`'s `5` is still bound
    positionally and still resolves `<ws>\\5`. The gap is narrower than it was
    and it is not gone.

    Still NOT closed by GNU decomposition, and that reason is unchanged: a
    single-dash token is ONE parameter NAME in PowerShell, so letter-run
    decomposition is wrong token-for-token for a cmdlet. Closing this case means
    extending the roster to the read cmdlets, which is a scope the landing slice
    did not carry.

    WHEN THAT LANDS, THIS TEST GOES RED. Delete it then; do not weaken it.
    A bash-only measurement is how 0d's named-parameter defect shipped, so the
    gap is pinned in the suite rather than left in a handback nobody re-reads.
    """
    effs = _effects(ws, command, tool="powershell")
    assert any(p.endswith("\\" + phantom) for _c, p in effs), (
        f"the PS phantom is GONE -- if that is deliberate, delete this pin and "
        f"say so; if not, something else changed: {effs}")


def test_t6_the_bash_walk_is_what_gained_the_role_map(ws):
    """The gate that keeps the PS gap from becoming a PS DEFECT: the GNU
    decomposition is threaded off the WALK, never the verb spelling. Measured,
    `Get-Alias cp` is `Copy-Item` -- one spelling, two grammars -- so a fix
    keyed to the verb name would hand a cmdlet GNU handling."""
    assert ("READ", "/etc/passwd") in _effects(ws, "touch -r /etc/passwd newfile")
    ps = _effects(ws, "touch -r /etc/passwd newfile", tool="powershell")
    assert not any(c == "READ" and p == "/etc/passwd" for c, p in ps), (
        "the PS walk started decomposing GNU letter runs -- that is the R2 "
        f"defect wearing a new label: {ps}")
