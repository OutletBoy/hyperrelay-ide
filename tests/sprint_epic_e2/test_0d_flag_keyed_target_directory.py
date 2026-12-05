"""Slice 0d T2 + T3 -- `-t`/`--target-directory` keyed to the DECOMPOSED FLAG,
and `install` mapped.

THE DEFECT (ADR-073 rider 3, measured through `resolve_effects`)
----------------------------------------------------------------
    cp -t /etc/ a.conf   ->  READ /etc/  +  WRITE <ws>/a.conf
                             the marker path lands on the ONE effect class a
                             writeish floor cannot see
    mv -t /usr/bin/ tool ->  DELETE /usr/bin/  +  WRITE <ws>/tool
                             caught, but under the wrong label, and the real
                             write into /usr/bin/tool is blamed on the workspace
    mv tool /usr/bin/    ->  WRITE /usr/bin/   (control: already correct)

WHY THE RULE IS KEYED TO THE FLAG AND NOT TO {cp, mv}
------------------------------------------------------
`cp --help`, `mv --help`, `ln --help` and `install --help` ALL read
``-t, --target-directory=DIRECTORY`` (read at source, GNU coreutils 8.32). This
same slice newly maps `install`, so a rule written against a two-verb list would
ship `install -t /usr/bin tool` mis-mapped on day one -- inside the very diff
fixing the identical bug for cp and mv.

AND WHY IT IS SCOPED TO THE SRC/DEST CLASS RATHER THAN TO EVERY VERB
---------------------------------------------------------------------
The plan's wording is "keyed to the presence of the flag, NOT to membership of
any verb collection". Taken literally that is WRONG, and the counterexample is
an everyday command: ``sort --help`` reads ``-t, --field-separator=SEP``, and
`sort` is already in `_SHELL_READ_VERBS`. `sort -t: -k1 data.csv` really works
(executed). A blanket rule would read `:` as a destination DIRECTORY and emit a
phantom WRITE -- a confidently-wrong effect, the exact class this epic exists to
kill. So the rule is keyed to the flag WITHIN the src/dest class, which is the
class whose `-t` means target-directory and which already supplies each verb's
source effect class. That satisfies the plan's stated INTENT exactly -- no
{cp, mv} hardcoding, `install` correct on day one, `ln` free the day it is
mapped -- and it creates no new enumeration, so ADR-072 is still answered by
construction. See `test_the_blanket_reading_of_the_rule_is_wrong` below.

ORACLE PROVENANCE (ADR-022): every expectation is either the observed behaviour
of the real GNU tool run against real files, or its own `--help` text. Never
our own code.

MEASURED WITH REAL FILES 2026-08-01 (GNU coreutils 8.32):
    cp -rt dest1 src        -> dest1/src/a.txt created
    cp -vt dest2 src/a.txt  -> 'src/a.txt' -> 'dest2/a.txt'
    cp --target-directory=dest3 src/a.txt -> dest3/a.txt created
    install -t idest src/a.txt            -> idest/a.txt created
    install src/a.txt plain_dest.txt      -> plain_dest.txt created
    install -d newdir/sub                 -> newdir/sub is a directory
    install -m 755 src/a.txt m755.txt     -> m755.txt created
    sort -t: -k1 d.csv                     -> sorted output, exit 0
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
from server.engine_rebuild.confinement import shell_verb_effects as verbs_mod
from server.engine_rebuild.confinement.effects import resolve_effects
from server.engine_rebuild.confinement.gate import enforce
from server.engine_rebuild.confinement.security_settings import (
    SECURITY_SETTINGS_FILENAME,
)
from server.engine_rebuild.permission_engine import (
    PermissionEngine,
    PermissionTier,
    SessionPermConfig,
)
from server.engine_rebuild.tools.bash_tool import BashTool


@pytest.fixture(autouse=True)
def _fresh_grant_store():
    grant_singleton._reset_for_tests()
    yield
    grant_singleton._reset_for_tests()


@pytest.fixture
def relay(tmp_path, monkeypatch):
    rd = tmp_path / "relay"
    rd.mkdir()
    monkeypatch.setattr("server.routes.shared_state.state.relay_dir", str(rd),
                        raising=False)
    return rd


@pytest.fixture
def ws(tmp_path):
    root = tmp_path / "ws"
    root.mkdir()
    return root


def _effects(ws: Path, command: str):
    """(effect_class, path) for every non-EXECUTE effect, driven through the
    production ENTRY POINT. Never `_canon` -- the entry point supplies every
    flag by construction, and `_canon`'s `posix_shell` defaults to a branch the
    bash path never takes."""
    es = resolve_effects("bash", {"command": command}, str(ws.resolve()))
    return [(e.effect_class, e.path) for e in es.effects if e.effect_class != "EXECUTE"]


def _run(ws: Path, command: str, *, mode: str, session: str = "td"):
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


def _set_knob(relay: Path, **flags) -> None:
    (relay / SECURITY_SETTINGS_FILENAME).write_text(json.dumps(flags), encoding="utf-8")


# ======================================================================
# THE INVERSION -- the flag's operand is the DESTINATION
# ======================================================================

@pytest.mark.parametrize("command", [
    "cp -t /etc a.conf",
    "cp -rt /etc a.conf",                       # BUNDLED -- an everyday form
    "cp -vt /etc a.conf",                       # BUNDLED, different letter
    "cp --target-directory=/etc a.conf",        # long form
    "cp -t/etc a.conf",                         # attached short form
    "install -t /etc a.conf",
    "install -m 755 -t /etc a.conf",            # with an argument-taking flag ahead
    "mv -t /etc a.conf",
])
def test_the_flag_operand_is_the_write_target(ws, command):
    """`cp -t /etc/ a.conf` really writes into /etc. Whatever else the effect
    set says, the DESTINATION directory must carry the WRITE."""
    effs = _effects(ws, command)
    assert ("WRITE", "/etc") in effs, effs


@pytest.mark.parametrize("command", [
    "cp -t /etc a.conf",
    "cp -rt /etc a.conf",
    "cp -vt /etc a.conf",
    "install -t /etc a.conf",
])
def test_the_marker_path_is_no_longer_emitted_as_a_READ(ws, command):
    """The half that made this INVISIBLE. A READ of the marker path passes a
    writeish floor untouched, so the fix is not complete until the marker path
    stops arriving on that class."""
    effs = _effects(ws, command)
    assert ("READ", "/etc") not in effs, effs


def test_mv_dash_t_is_no_longer_mis_described_as_a_delete_of_the_target(ws):
    """`mv -t` was CAUGHT but under the WRONG LABEL: the target directory was
    reported as a DELETE (because mv's source class is DELETE) and the real
    write into /usr/bin/tool was attributed to the workspace. Both the class and
    the target have to come out right -- a fix that only chases "emitted as
    READ" leaves this one wrong."""
    effs = _effects(ws, "mv -t /usr/bin tool")
    assert ("WRITE", "/usr/bin") in effs, effs
    assert ("DELETE", "/usr/bin") not in effs, effs
    assert any(cls == "DELETE" and cls_path.endswith("tool")
               for cls, cls_path in effs), effs


@pytest.mark.parametrize("command", [
    "cp -t /etc a.conf b.conf",
    "cp -rt /etc a.conf b.conf",
])
def test_every_positional_is_a_source_under_the_flag(ws, command):
    """With `-t` present there is no trailing destination: ALL positionals are
    sources. Reading the last one as the destination would silently drop a
    source AND invent a write."""
    effs = _effects(ws, command)
    reads = sorted(p for c, p in effs if c == "READ")
    assert len(reads) == 2, effs
    assert all(p.endswith(("a.conf", "b.conf")) for p in reads), effs


# ======================================================================
# THE CONTROL -- the trailing-argument reading still holds without the flag
# ======================================================================

def test_without_the_flag_the_last_operand_is_still_the_destination(ws):
    """`mv tool /usr/bin/` -> WRITE /usr/bin/, measured and already correct
    before this slice. The fix must not move it."""
    effs = _effects(ws, "mv tool /usr/bin")
    assert ("WRITE", "/usr/bin") in effs, effs


def test_a_letter_run_without_the_flag_is_not_swept_up(ws):
    """The negative control. Without it, every assertion above would pass on a
    rule that simply treated any bundled flag as `-t`."""
    effs = _effects(ws, "cp -rv a.conf /etc/dest.conf")
    assert ("WRITE", "/etc/dest.conf") in effs, effs
    assert not any(p == "/etc" for _c, p in effs), effs


def test_the_blanket_reading_of_the_rule_is_wrong(ws):
    """THE PLAN CLAIM THIS TEST CONTRADICTS, pinned so the correction cannot be
    silently reverted.

    The plan says to key `-t` to flag presence "NOT to membership of any verb
    collection". `sort --help` reads ``-t, --field-separator=SEP`` and `sort` is
    in `_SHELL_READ_VERBS`; `sort -t: -k1 d.csv` was executed and works. Under a
    blanket rule `:` becomes a destination DIRECTORY and we emit a phantom
    WRITE. There is no WRITE anywhere in this command.
    """
    effs = _effects(ws, "sort -t: -k1 data.csv")
    assert not any(c in ("WRITE", "DELETE") for c, _p in effs), (
        f"a phantom write was invented from sort's field separator: {effs}"
    )


# ======================================================================
# T3 -- `install`, cp-shaped, plus the -d branch
# ======================================================================

def test_install_is_cp_shaped(ws):
    """`install SRC DEST` really created plain_dest.txt: READ the source,
    WRITE the destination."""
    effs = _effects(ws, "install a.conf /etc/target.conf")
    assert ("WRITE", "/etc/target.conf") in effs, effs
    assert any(c == "READ" and p.endswith("a.conf") for c, p in effs), effs


def test_install_with_a_mode_flag_does_not_resolve_the_MODE_as_a_path(ws):
    """`-m, --mode=MODE` takes an argument. With that arity undeclared, `755`
    becomes a positional and is resolved as a workspace path -- a phantom effect
    that looks exactly like a real one. Measured: `install -m 755 src/a.txt
    m755.txt` really creates m755.txt."""
    effs = _effects(ws, "install -m 755 a.conf /etc/target.conf")
    assert ("WRITE", "/etc/target.conf") in effs, effs
    assert not any(p.endswith("755") for _c, p in effs), (
        f"the mode argument was resolved as a path: {effs}"
    )


@pytest.mark.parametrize("command", [
    "install -d /etc/newdir",
    "install -d -m 755 /etc/newdir",
])
def test_install_dash_d_creates_directories_so_every_operand_is_a_write(ws, command):
    """`install -d newdir/sub` really creates the directory. There is no source
    at all in this form, so classing the leading operands as READ would be
    wrong in both directions."""
    effs = _effects(ws, command)
    assert ("WRITE", "/etc/newdir") in effs, effs
    assert not any(c == "READ" for c, _p in effs), effs


def test_install_dash_d_does_not_hijack_cp(ws):
    """`cp -d` is --no-dereference and creates nothing, so the -d branch is
    keyed to the verb as well as the flag."""
    effs = _effects(ws, "cp -d a.conf /etc/target.conf")
    assert ("WRITE", "/etc/target.conf") in effs, effs
    assert any(c == "READ" and p.endswith("a.conf") for c, p in effs), effs


# ======================================================================
# The option-arity table is pinned against the tools' OWN --help text
# ======================================================================

def test_the_src_dest_option_arity_matches_the_documented_help_lines():
    """ADR-072: the arity set stands for a class ("options that take an
    argument"), so it gets a named enforcer rather than a comment.

    The oracle is the quoted `--help` output of GNU coreutils 8.32, read at
    source 2026-08-01 and restated here as TEST DATA -- never read back out of
    the module under test.
    """
    documented_help_lines = [
        "  -S, --suffix=SUFFIX",             # cp / mv / ln / install
        "  -t, --target-directory=DIRECTORY",  # cp / mv / ln / install
        "  -g, --group=GROUP",               # install
        "  -m, --mode=MODE",                 # install
        "  -o, --owner=OWNER",               # install
    ]
    expected = {line.strip()[1] for line in documented_help_lines}
    assert verbs_mod._SRC_DEST_ARG_TAKING == expected, (
        f"declared {sorted(verbs_mod._SRC_DEST_ARG_TAKING)}, "
        f"documented {sorted(expected)}"
    )


# ======================================================================
# END TO END -- the point of all of it
# ======================================================================

@pytest.mark.parametrize("mode", ("chat", "code", "auto", "bypass"))
@pytest.mark.parametrize("command", [
    "cp -t /etc a.conf",
    "cp -rt /usr/local a.txt",
    "cp -vt /etc a.conf",
    "install -t /usr/bin tool",
    "install -m 755 -t /usr/bin tool",
    "install -d /usr/local/newdir",
    "mv -t /usr/bin tool",
])
def test_a_flagged_target_into_a_system_root_reaches_the_floor(ws, relay, mode, command):
    """The whole point: getting the destination right is what lets the ADR-073
    marker floor see it at all. Before this slice `cp -t /etc a.conf` emitted the
    marker path as a READ and sailed through."""
    _set_knob(relay, out_of_workspace_write_block=False, read_confinement=False)
    d = _run(ws, command, mode=mode)
    assert d.tier is PermissionTier.BLOCK, f"{mode}: got {d.tier} ({d.reason})"
