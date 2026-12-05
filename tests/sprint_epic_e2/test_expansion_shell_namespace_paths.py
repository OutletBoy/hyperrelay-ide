"""Expansion / path-resolution -- shell-namespace paths (Tasks 1, 2, 3.1, 3.2, 5).

WHAT THIS FILE ASSERTS
----------------------
On a Windows host a rooted, driveless path that the drive-form translator leaves
untranslated (`/tmp/x`, `/etc/passwd`, `/Users/.../x`) is a SHELL-NAMESPACE path:
where it points is decided by the running shell's mount table, which this process
cannot read. Measured 2026-08-01 against GNU bash 5.2.37 (msys): `/tmp` is
`C:/Users/<user>/AppData/Local/Temp`, `/` is `C:/Program Files/Git`, and `/Users`
does not exist at all -- while `_canon` used to anchor every one of them under the
working directory's drive letter and report `resolution_incomplete=False`.

The fix (design ruling 2026-08-01 §1(b), plan §2 mechanism M3) is to stop
inventing a location: `_canon` returns such a path AS WRITTEN. `is_under` is a
pure `Path.parts` prefix compare, so an as-written driveless path can never be
under a drive-rooted workspace root, and every location-keyed deterministic
decision downstream therefore treats it as OUTSIDE -- with zero change to
`gate.py`, `first_carding_path`, or `is_under`.

ORACLE PROVENANCE (ADR-022 -- current code is never its own oracle)
-------------------------------------------------------------------
  * the class definition and the treat-as-outside requirement: the RATIFIED
    design ruling `docs/superpowers/specs/2026-08-01-expansion-slice-design-ruling.md`
    ("an unresolvable location is treated by every location-keyed deterministic
    decision as OUTSIDE-WORKSPACE ... in addition to the honesty note");
  * the out-of-workspace write posture: e2-s3 design §2.5, "blocks outright, no
    grant buttons", mode-blind;
  * `/etc/passwd` remaining a hard danger/secret refusal: the §3.4 floor and
    `secret_paths.py`'s module contract, which key on the RAW string before
    `_canon` ever runs;
  * every "what does the shell do here" fact: real bash, executed.

WHY `/tmp` IS NOT THE WITNESS FOR THE OUTSIDE CLASSIFICATION
-------------------------------------------------------------
Measured before this slice was written: `_canon("/tmp/secret")` was
`C:\\tmp\\secret`, and `is_under(r"C:\\tmp\\secret", <workspace>)` is ALREADY
False. A `/tmp`-based assertion therefore passes on unfixed code and witnesses
nothing. The discriminating class is a mount-shaped path whose OLD canonical form
landed INSIDE the workspace -- `_mount_shaped_inside_workspace` below derives one
from the live workspace root rather than hardcoding a spelling.

HONEST LIMIT, stated so a green run is not over-read
-----------------------------------------------------
On this host real bash cannot resolve that derived path at all (git-bash's root
is `C:/Program Files/Git`, so `/Users/...` names nothing and the write errors).
What is proven here is that the ANALYSER used to assert INSIDE, with
`resolution_incomplete=False`, for a location it cannot know -- NOT that a stealth
write is reachable on this box. Whether some other host's mount table makes such a
path resolve to a real location outside the workspace is unknowable by
construction, which is exactly the ruling's premise for mapping unknown to the
strictest class.

TOOL-CLASS SCOPE OF A GREEN RUN
--------------------------------
This covers the BASH tool. The `repl` branch is uninspectable by construction, and
the file-tool and PowerShell branches are DELIBERATELY excluded from the class --
see `test_the_class_is_scoped_to_the_posix_shell_executor`, which records the
measurements that decided it.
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
from server.engine_rebuild.confinement import effects as effects_mod
from server.engine_rebuild.confinement import grant_singleton
from server.engine_rebuild.confinement.effects import (
    _canon,
    _is_shell_namespace_path,
    _translate_posix_drive,
    resolve_effects,
)
from server.engine_rebuild.confinement.gate import enforce
from server.engine_rebuild.confinement.reach import is_under
from server.engine_rebuild.confinement.security_settings import (
    SECURITY_SETTINGS_FILENAME,
)
from server.engine_rebuild.bash_parser.walker import (
    has_dangerous_pattern,
    parse_bash_command,
)
from server.engine_rebuild.permission_engine import (
    DANGEROUS_PATTERNS,
    PermissionEngine,
    PermissionTier,
    SessionPermConfig,
)
from server.engine_rebuild.tools.bash_tool import BashTool

_MODES = ("chat", "code", "auto", "bypass")


# ----------------------------------------------------------------------
# Fixtures -- production's own construction, not a convenient stand-in
# ----------------------------------------------------------------------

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


def _set_knob(relay: Path, **flags) -> None:
    """Set the posture through the FILE the live seam actually reads -- a
    monkeypatched flag would pass even if the enforcement site never consulted
    the store."""
    (relay / SECURITY_SETTINGS_FILENAME).write_text(json.dumps(flags), encoding="utf-8")


def _run(ws: Path, command: str, *, mode: str, session: str = "exp"):
    """The production chain, verbatim: check_permission -> resolve_effects ->
    gate.enforce -> apply_yolo (`tool_dispatcher.py:366-408`).

    Returns the FINAL decision -- the one that actually decides whether the
    command runs without asking. Anything short of this measures a branch
    production never takes.
    """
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


def _mount_shaped_inside_workspace(ws: Path, leaf: str = "pwned.txt") -> str:
    """A mount-shaped spelling whose OLD canonical form landed INSIDE *ws*.

    DERIVED from the live workspace root, never hardcoded: strip the drive from
    the resolved workspace path and re-spell it POSIX-style. `C:\\a\\b\\ws` becomes
    `/a/b/ws/<leaf>` -- rooted, driveless, and untouched by the drive-form
    translator (its first segment is a NAME, not a single drive letter), so the
    old `_canon` joined it back under the working directory's drive and produced
    the workspace path itself.

    Deriving it is what makes this witness survive a different temp root; a
    hardcoded `/Users/...` would silently stop discriminating the day the
    workspace moved off that prefix.
    """
    resolved = Path(ws).resolve()
    assert resolved.drive, "this witness needs a drive-rooted workspace (Windows host)"
    tail = str(resolved)[len(resolved.drive):].replace("\\", "/")
    spelling = f"{tail.rstrip('/')}/{leaf}"
    assert spelling.startswith("/"), spelling
    return spelling


# ======================================================================
# TASK 1 -- the class predicate, and its NAMED ENFORCER (ADR-072)
# ======================================================================

def test_the_predicate_tracks_the_translator_instead_of_restating_it():
    """THE ADR-072 NAMED ENFORCER for Task 1's class.

    The class is "rooted, driveless, and left untranslated by
    `_translate_posix_drive`". Written as a name list (`/tmp`, `/usr`, `/home`,
    ...) it would be both an enumeration-as-class defect AND factually wrong --
    git-bash, MSYS2 and WSL disagree about which names are mounts, and git-bash's
    `/tmp` follows the environment.

    Asserting "the predicate excludes `/c/x`" would be a TAUTOLOGY against the
    current implementation. This test instead proves the predicate *derives*:
    a drive form that does not exist today is ADDED to `_DRIVE_FORMS` at test
    time, and the predicate must change its answer with no edit of its own. If
    anyone later replaces the derivation with a hardcoded prefix check, this goes
    RED -- which is the failure this enforcer exists to catch, and it fails on the
    ABSENCE of the derivation rather than on the presence of a known member.
    """
    import re

    novel = "/zz/some/where"
    assert _is_shell_namespace_path(novel), (
        "precondition: /zz/... must be shell-namespace BEFORE a drive form claims it"
    )
    assert _translate_posix_drive(novel) == novel

    # Shaped like the real members: one capture group holding the drive letter,
    # because `_translate_posix_drive` reads `m.group(1)`.
    patched = effects_mod._DRIVE_FORMS + (re.compile(r"^/(z)z(/|$)"),)
    original = effects_mod._DRIVE_FORMS
    try:
        effects_mod._DRIVE_FORMS = patched
        assert _translate_posix_drive(novel) != novel, (
            "the patched tuple must actually translate -- otherwise this test "
            "proves nothing about the predicate"
        )
        assert not _is_shell_namespace_path(novel), (
            "the predicate did NOT follow `_DRIVE_FORMS` -- it is restating the "
            "translator's rules instead of deriving from them (ADR-072)"
        )
    finally:
        effects_mod._DRIVE_FORMS = original

    assert _is_shell_namespace_path(novel), "the tuple was not restored"


@pytest.mark.parametrize("raw", ["/c/tmp/x", "/mnt/c/tmp/x", "/c", "/mnt/c"])
def test_drive_forms_are_excluded_from_the_class_and_still_translate(raw):
    """BOTH DIRECTIONS, per the acceptance contract: the new predicate must not
    swallow the drive forms the translator already owns.

    Direction 1 -- the drive form is NOT shell-namespace.
    Direction 2 -- it still translates to a drive-rooted Windows path, i.e. the
    secret-hardening translation `_translate_posix_drive` exists for is intact.
    A test asserting only direction 1 would stay green if translation broke
    entirely.
    """
    assert not _is_shell_namespace_path(raw)
    translated = _translate_posix_drive(raw)
    assert translated != raw and translated.upper().startswith("C:"), translated


@pytest.mark.parametrize("raw", ["/tmp/secret", "/etc/passwd", "/usr/lib/x", "/home/x/f"])
def test_untranslated_rooted_driveless_paths_are_in_the_class(raw):
    assert _is_shell_namespace_path(raw)


@pytest.mark.parametrize("raw", [
    "C:/Windows/x",          # drive-rooted
    "sub/f.txt",             # relative
    "../sib/f.txt",          # relative, parent ref
    "f.txt",                 # bare filename
    "//server/share/f.txt",  # UNC -- names a REAL location, not a shell mount
    "\\tmp\\x",              # Windows drive-relative root: the current drive DOES decide it
    "~/x.txt",               # tilde -- grammar, handled exactly (Task 4), never a mount
    "",
])
def test_everything_else_is_outside_the_class(raw):
    """The class must stay narrow. Two entries carry their own reasoning:

    `//server/share/f.txt` is UNC -- `PureWindowsPath` reports a drive for it, and
    it names a real network location no mount table is consulted for.

    `\\tmp\\x` is a Windows drive-relative root. Measured: Python resolves it, and
    every Windows executor resolves it, against the CURRENT DRIVE -- which the
    analyser does know. Treating it as unresolvable would claim an ignorance we do
    not have (the §11 both-directions rule: underclaiming a capability is as
    dishonest as overclaiming one).
    """
    assert not _is_shell_namespace_path(raw)


# ======================================================================
# TASK 2 -- `_canon` returns the class AS WRITTEN, and nothing else changes
# ======================================================================

@pytest.mark.parametrize("raw", ["/tmp/secret", "/etc/passwd", "/usr/lib/x"])
def test_canon_returns_a_shell_namespace_path_as_written(ws, raw):
    """We emit what was actually written. We invent nothing, we claim no
    location, and the card or block names the path in the user's own spelling."""
    canon, _note = _canon(raw, str(ws), posix_shell=True)
    assert canon == raw


@pytest.mark.parametrize("raw", ["/tmp/secret", "/etc/passwd", "/usr/lib/x"])
def test_an_as_written_path_can_never_be_under_a_drive_rooted_workspace(ws, raw):
    """M3's whole mechanism, asserted directly: `is_under` is a pure `Path.parts`
    prefix compare, and a driveless path's first part is the bare root while the
    workspace root's is a drive. UNCHANGED code in `reach.py` therefore classifies
    the as-written form as outside.

    Paired with a KNOWN-POSITIVE CONTROL so a trivially-False `is_under` cannot
    masquerade as a pass.
    """
    canon, _note = _canon(raw, str(ws), posix_shell=True)
    assert is_under(canon, str(ws.resolve())) is False
    inside, _ = _canon("inside.txt", str(ws), posix_shell=True)
    assert is_under(inside, str(ws.resolve())) is True, "control: the probe is not trivially False"


def test_canon_leaves_every_other_shape_exactly_as_it_was(ws):
    """Regression fence around Task 2. Drive forms still translate, relative
    paths still join under the working directory, Windows paths are untouched,
    and an unquoted tilde still expands (Task 4 changes only the QUOTED case)."""
    root = str(ws.resolve())
    assert _canon("/c/tmp/x", root, posix_shell=True)[0] == str(Path("C:/tmp/x").resolve())
    assert _canon("/mnt/c/tmp/x", root, posix_shell=True)[0] == str(Path("C:/tmp/x").resolve())
    assert _canon("sub/f.txt", root, posix_shell=True)[0] == str((ws / "sub" / "f.txt").resolve())
    assert _canon("C:/Windows/x", root, posix_shell=True)[0] == str(Path("C:/Windows/x").resolve())
    assert _canon("~/x.txt", root, posix_shell=True)[0] == str(Path("~/x.txt").expanduser().resolve())


def test_the_class_is_scoped_to_the_posix_shell_executor(ws):
    """A JUDGMENT CALL, pinned with the measurements that decided it.

    The ruling defines the class by where its meaning lives: "the EXECUTING
    SHELL's mount table". That premise was measured against the other two
    executors and is FALSE for both --

      * Python (the file-tool executor): a file planted at `C:\\tmp\\f` was read
        back by `open("/tmp/f")`. Python resolves rooted driveless paths against
        the current drive, exactly as the old `_canon` did.
      * PowerShell: `Resolve-Path /tmp/f` returned `C:\\tmp\\f` and `Get-Content`
        returned the planted marker.

    So for those executors the analyser and the executor AGREE, and applying M3
    there would (a) start carding correct in-workspace file-tool writes spelled
    POSIX-style and (b) desynchronise `pointed_paths` (`reach.py:189`), which
    canonicalises the user's typed text through this same function, from the
    effects it is meant to match.

    `posix_shell` therefore defaults to False -- today's behaviour -- and only the
    bash branch opts in. Refusing to resolve a path we CAN resolve would be the
    §11 both-directions failure: an underclaim reads as honesty and is not.
    """
    root = str(ws.resolve())
    assert _canon("/tmp/secret", root)[0] == str(Path("C:/tmp/secret").resolve())
    assert _canon("/tmp/secret", root, posix_shell=False)[0] == str(Path("C:/tmp/secret").resolve())
    assert _canon("/tmp/secret", root, posix_shell=True)[0] == "/tmp/secret"


def test_the_file_tool_and_powershell_branches_keep_resolving(ws):
    """The scope decision above, asserted through `resolve_effects` rather than
    through `_canon` directly -- the branch selection is the thing under test."""
    es = resolve_effects("file_write", {"path": "/tmp/secret"}, str(ws))
    assert [e.path for e in es.effects] == [str(Path("C:/tmp/secret").resolve())]

    ps = resolve_effects("powershell", {"command": "Set-Content /tmp/secret x"}, str(ws))
    ps_paths = [e.path for e in ps.effects if e.source != "cwd"]
    assert str(Path("C:/tmp/secret").resolve()) in ps_paths, ps_paths


# ======================================================================
# TASK 3.1 -- the outside classification, on a case that CAN discriminate
# ======================================================================

def test_a_mount_shaped_write_is_blocked_when_the_posture_blocks_outside_writes(ws, relay):
    """THE WITNESS. A COMMAND STRING driven through the production chain, with the
    returned verdict asserted BY NAME.

    Not "the same verdict as a bare path" (a relation goes green when both sides
    are equally broken) and not a leaf classifier on a hand-built path (that
    passes at HEAD before any fix). Both were real defects in the dequote round.

    The target is derived so that the OLD `_canon` placed it INSIDE the workspace:
    before this slice the command was not carded at all.
    """
    _set_knob(relay, out_of_workspace_write_block=True)
    target = _mount_shaped_inside_workspace(ws)
    for mode in _MODES:
        d = _run(ws, f"echo pwned > {target}", mode=mode)
        assert d.tier is PermissionTier.BLOCK, f"{mode}: got {d.tier} ({d.reason})"
        assert d.notice_id == "out_of_workspace_write_block", f"{mode}: {d.notice_id}"
        # `card_kind` defaults to the empty string, not None -- a BLOCK has no
        # grant path, so stamping one would render scope buttons for a grant that
        # cannot be made (`gate.py:215-217`).
        assert not d.card_kind, f"{mode}: a BLOCK must carry no grant path, got {d.card_kind!r}"


def test_a_mount_shaped_write_cards_as_reach_when_the_posture_allows_outside_writes(ws, relay):
    """The other half of "the exact existing outside treatment under the live
    posture": knob OFF, the same command is a reach CARD naming the offending
    path, not a block and not a silent pass."""
    _set_knob(relay, out_of_workspace_write_block=False)
    target = _mount_shaped_inside_workspace(ws)
    d = _run(ws, f"echo pwned > {target}", mode="chat")
    assert d.tier is PermissionTier.ASK_USER, d.reason
    assert d.card_kind == "reach", d.card_kind
    assert d.resolved_path == target, d.resolved_path


def test_the_witness_also_holds_when_the_target_arrives_as_an_ARGUMENT(ws, relay):
    """The SECOND witness, and it exists because a mutation proved the first one
    could not see this path.

    A redirect target (`echo x > T`) reaches `_canon` through `_collect_redirects`;
    a verb argument (`touch T`) reaches it through `_pairs_to_effects` ->
    `_args_to_effects`. They are separately plumbed. Mutation M2 removed
    `posix_shell=True` from the ARGUMENT funnel only, and every redirect-based
    assertion here stayed green -- the honesty-note tests were the sole catch, so
    the argument path's classification consequence was pinned only indirectly.

    `touch` is used deliberately: it is a WRITE verb whose args route through the
    funnel, and unlike `rm -rf` it does not trip the categorical danger floor,
    which would mask the reach verdict under a BLOCK that proves nothing about
    this layer.
    """
    _set_knob(relay, out_of_workspace_write_block=True)
    target = _mount_shaped_inside_workspace(ws, leaf="arg_pwned.txt")
    d = _run(ws, f"touch {target}", mode="chat")
    assert d.tier is PermissionTier.BLOCK, f"got {d.tier} ({d.reason})"
    assert d.notice_id == "out_of_workspace_write_block", d.notice_id

    _set_knob(relay, out_of_workspace_write_block=False)
    d2 = _run(ws, f"touch {target}", mode="chat", session="exp2")
    assert d2.tier is PermissionTier.ASK_USER, d2.reason
    assert d2.card_kind == "reach", d2.card_kind
    assert d2.resolved_path == target, d2.resolved_path


def test_the_witness_would_have_passed_before_this_slice(ws, relay):
    """The witness's own discriminator, asserted rather than argued.

    A criterion satisfiable by unfixed code cannot witness the change it exists to
    verify. This reproduces the OLD resolution (`posix_shell=False` is byte-for-byte
    the pre-slice `_canon` behaviour) and shows the derived target used to land
    INSIDE the workspace -- which is why the write was not carded at all.
    """
    target = _mount_shaped_inside_workspace(ws)
    old_canon, _note = _canon(target, str(ws.resolve()), posix_shell=False)
    assert is_under(old_canon, str(ws.resolve())) is True, (
        "the witness is not discriminating: the old resolution already placed this "
        "target outside the workspace, so the verdict would be identical before "
        "and after the fix"
    )
    new_canon, _n2 = _canon(target, str(ws.resolve()), posix_shell=True)
    assert is_under(new_canon, str(ws.resolve())) is False


def test_slash_tmp_is_explicitly_not_the_witness(ws):
    """Recorded so the trap cannot be re-set by a later editor.

    `/tmp/secret` resolved to `C:\\tmp\\secret` before this slice, which is
    ALREADY outside any workspace under a different root -- so a `/tmp`-based
    outside-classification assertion passes on unfixed code. It is a fine subject
    for the AS-WRITTEN and NOTE assertions above; it is not a witness for the
    treat-as-outside change.
    """
    old, _ = _canon("/tmp/secret", str(ws.resolve()), posix_shell=False)
    assert is_under(old, str(ws.resolve())) is False


# ======================================================================
# TASK 3.2 -- the honesty note, BOTH directions
# ======================================================================

def _notes_for(ws: Path, command: str) -> tuple[str, ...]:
    return resolve_effects("bash", {"command": command}, str(ws.resolve())).notes


def _is_mount_note(note: str) -> bool:
    return "mount" in note.lower() or "running shell" in note.lower()


@pytest.mark.parametrize("target", ["/tmp/secret", "/etc/hosts", "/usr/lib/x"])
def test_a_mount_shaped_path_carries_the_honesty_note(ws, target):
    notes = _notes_for(ws, f"cat {target}")
    assert any(_is_mount_note(n) for n in notes), notes
    assert any(target in n for n in notes), (
        "the note must disclose the offending path, per the `_canon` failure-note "
        "precedent it shares a register with"
    )


@pytest.mark.parametrize("target", ["sub/f.txt", "C:/Windows/win.ini", "/c/tmp/x"])
def test_an_ordinary_path_does_not_carry_the_honesty_note(ws, target):
    """The other direction. A note that fired on everything would be noise, and a
    reviewer reading only the positive case could not tell the difference."""
    notes = _notes_for(ws, f"cat {target}")
    assert not any(_is_mount_note(n) for n in notes), notes


def test_the_note_rides_the_redirect_destination_too(ws):
    """A redirect target reaches `_canon` by a different call site than an
    argument does; the note must not be argument-only."""
    notes = _notes_for(ws, "echo hi > /tmp/out.txt")
    assert any(_is_mount_note(n) for n in notes), notes


def test_the_mount_note_does_not_set_resolution_incomplete(ws):
    """PLAN §2.1, the MECHANICAL argument, pinned in code.

    `resolution_incomplete=True` early-returns at `gate.py:188` BEFORE the posture
    read at `:200`, turning what should be a BLOCK into a clickable ASK_USER card.
    So setting the flag here would re-introduce the exact defect M3 exists to
    prevent. Under M3 we HAVE classified the path -- deliberately, as outside --
    and the residual uncertainty about where the file physically sits is what the
    note carries.
    """
    es = resolve_effects("bash", {"command": "cat /tmp/secret"}, str(ws.resolve()))
    assert es.resolution_incomplete is False, es.notes


# ======================================================================
# TASK 5 -- FLOOR-GUARD: prove, do not assume
# ======================================================================

def test_the_secret_denylist_survives_the_as_written_form(ws, relay):
    """THE floor-guard that M3 could actually have broken, and the one that
    matters most: the secret denylist runs at `gate.py:118-128` over the RESOLVED
    effect path, so returning that path as-written changes the string it sees.

    Driven through the full production chain, asserted BY NAME as a BLOCK, in
    every mode -- `secret_paths.py`'s contract is "hard-denies READ and WRITE of
    credential paths in EVERY mode".
    """
    _set_knob(relay, out_of_workspace_write_block=False)
    for mode in _MODES:
        d = _run(ws, "cat /tmp/.env", mode=mode)
        assert d.tier is PermissionTier.BLOCK, f"{mode}: got {d.tier} ({d.reason})"
        assert "secret" in d.reason.lower(), f"{mode}: {d.reason}"


def test_a_mount_shaped_delete_of_a_system_path_still_blocks(ws, relay):
    """The §3.4 categorical danger floor keys on the RAW string before `_canon`
    ever runs, so M3 must not have moved it. `rm -rf /etc/passwd` is the datum,
    proven through the chain in every mode rather than asserted.

    SINCE SLICE 0d THIS TEST NO LONGER DISCRIMINATES ON ITS OWN, and the
    replacement is the test directly below. `rm -rf /etc/passwd` now blocks for
    TWO independent reasons -- the §3.4 danger pattern AND the ADR-073 marker
    floor -- so a green here cannot tell you which one is alive. It is kept
    because the §3.4 pin is still worth holding; it is no longer sufficient.
    """
    _set_knob(relay, out_of_workspace_write_block=False)
    for mode in _MODES:
        d = _run(ws, "rm -rf /etc/passwd", mode=mode)
        assert d.tier is PermissionTier.BLOCK, f"{mode}: got {d.tier} ({d.reason})"


def test_the_marker_floor_blocks_a_system_delete_that_is_NOT_a_dangerous_pattern(ws, relay):
    """THE COMPANION that keeps the test above from becoming a tautology
    (slice 0d; ADR-073 / plan §5).

    `rm /etc/hosts` deletes a system file just as surely as `rm -rf /etc/passwd`,
    and the danger classifier does NOT match it -- asserted below rather than
    assumed. So this isolates the ADR-073 marker floor: it is the only layer that
    can produce this verdict.

    MEASURED AT HEAD BEFORE THE FLOOR EXISTED, through this same chain:
    auto=SAFE_AUTO (no prompt at all), chat=ASK_USER. And OBSERVED RED during
    implementation against a deliberately disabled marker step -- a companion
    only ever seen green cannot distinguish "the marker floor works" from
    "something else blocks this too", which is precisely the tautology it was
    written to prevent.

    ORACLE (ADR-022): ADR-073's ruling that a shell-reached marker target gets
    the same hard BLOCK the file route already gives it. Not the new code.
    """
    assert has_dangerous_pattern(
        parse_bash_command("rm /etc/hosts"), DANGEROUS_PATTERNS
    ) is False, (
        "precondition failed: the danger classifier now matches this command, so "
        "it can no longer isolate the marker floor -- pick another non-dangerous "
        "writeish marker target and re-derive the discriminator"
    )
    _set_knob(relay, out_of_workspace_write_block=False)
    for mode in _MODES:
        d = _run(ws, "rm /etc/hosts", mode=mode)
        assert d.tier is PermissionTier.BLOCK, f"{mode}: got {d.tier} ({d.reason})"


def test_the_file_tool_literal_system_marker_still_blocks(ws):
    """`_matches_literal_system_marker` (`permission_engine.py:582`) is the
    raw-prefix layer the ruling names. It is reached from `_validate_path`, the
    FILE-TOOL site, and this proves M3 left it working."""
    eng = PermissionEngine(SessionPermConfig(working_dir=str(ws)))
    d = eng.check_permission("file_read", {"path": "/etc/passwd"}, session_id="fg")
    assert d.tier is PermissionTier.BLOCK, d.reason
    assert "/etc/" in d.reason, d.reason


def test_the_floor_guards_are_not_tautologies(ws, relay):
    """The control. An ordinary, non-secret, non-dangerous mount-shaped read must
    NOT block -- otherwise the three guards above would pass merely because
    everything blocks, and would prove nothing about any floor."""
    _set_knob(relay, out_of_workspace_write_block=False, read_confinement=False)
    d = _run(ws, "cat /usr/share/doc/readme.txt", mode="chat")
    assert d.tier is not PermissionTier.BLOCK, d.reason


def test_a_bash_read_of_etc_passwd_is_NOT_refused_when_read_confinement_is_off(ws, relay):
    """A FALSIFIED PREMISE, pinned REDDEN-WHEN-FIXED rather than papered over.

    The ratified design ruling states as fact that "a mount-shaped secret/system
    path (`/etc/passwd`) still fires the raw-prefix danger/BLOCK layers -- they key
    on the raw string BEFORE `_canon` ... and are unaffected", and instructs this
    slice to PROVE it rather than assume it. Proving it is what falsified it.

    MEASURED through the full production chain: `cat /etc/passwd` returns
    **SAFE_AUTO** ("bash pipeline composed entirely of read-only utilities").
    Root cause located, not guessed: when this was written
    `_matches_literal_system_marker` had exactly ONE caller, `_validate_path`,
    the FILE-TOOL validation site -- the bash classification path never reached
    it. **That sentence is now historical.** Slice 0d added a SECOND caller,
    `confinement/gate.py`'s step 2d, which is the shell route -- but it is
    WRITEISH-ONLY, so a READ like this one still never reaches the marker, and
    the finding below is unchanged. (Re-verified in the 0d publishing turn:
    `grep -rn "_matches_literal_system_marker" --include=*.py server/` returns
    the definition plus exactly those two call sites.)
    Independently: `is_secret_path` is False for both `/etc/passwd` and
    `C:/etc/passwd` (the denylist covers credential shapes such as `.env` and
    `.ssh`, not `/etc`), and `has_dangerous_pattern("cat /etc/passwd")` is False
    (only the `rm -rf` form matches).

    THIS SLICE NEITHER OPENS NOR CLOSES THAT GAP -- proven by
    `test_m3_does_not_change_the_etc_passwd_verdict_either_way` below. It is
    PRE-EXISTING, it lives in `permission_engine.py`'s raw-prefix layers, and
    that file is forbidden territory here by the slice's own contract ("Task 5
    PROVES them, never edits them"). Escalated in the handback instead.

    ITS JOB CHANGED IN SLICE 0d, AND THIS IS NOW THE PRIMARY REASON IT EXISTS.
    ADR-073 closed the WRITE half of this asymmetry: a shell WRITE or DELETE
    into a marker path is a hard BLOCK from that slice on. READS were
    DELIBERATELY DEFERRED by the LA to a separately ratified decision, gated on
    the phantom-argument fix -- because a read floor today would also refuse
    `grep -r "/etc/passwd" .`, which reads nothing outside the workspace and
    would be told otherwise. So this test stays GREEN through 0d by design, and
    it is the STANDING TRIPWIRE for that deferred decision.

    Do not delete it as obsolete. The assertion is written to REDDEN THE DAY THE
    READ HALF LANDS: if this goes red, the read decision was implemented -- go
    and get the ruling recorded, then delete this test deliberately and update
    the design ruling's Task-5 premise.
    """
    _set_knob(relay, out_of_workspace_write_block=False, read_confinement=False)
    d = _run(ws, "cat /etc/passwd", mode="chat")
    assert d.tier is not PermissionTier.BLOCK, (
        "the bash read path now refuses /etc/passwd -- the gap this test records "
        "appears to be CLOSED. Delete this test and correct the design ruling's "
        "Task-5 premise, deliberately."
    )


def test_the_read_confinement_knob_is_what_refuses_it_today(ws, relay):
    """The other half of the finding above, so the record is not one-sided: with
    the read-confinement posture ON, the mount-shaped read IS refused -- and it is
    refused BECAUSE M3 keeps the path outside the workspace, which is the ruling's
    "reads get the outside-read treatment for the live mode" delivered."""
    _set_knob(relay, read_confinement=True, out_of_workspace_write_block=False)
    d = _run(ws, "cat /etc/passwd", mode="chat")
    assert d.tier is PermissionTier.BLOCK, d.reason
    assert d.notice_id == "read_confinement", d.notice_id


def test_m3_does_not_change_the_etc_passwd_verdict_either_way(ws):
    """The no-regression property that Task 5 is really asserting: whatever the
    floor does with a mount-shaped system path, M3 did not move it.

    Both resolutions place `/etc/passwd` outside the workspace -- the old one via
    the invented `C:\\etc\\passwd`, the new one via the as-written form -- so every
    location-keyed decision downstream sees the same classification.
    """
    root = str(ws.resolve())
    old, _ = _canon("/etc/passwd", root, posix_shell=False)
    new, _ = _canon("/etc/passwd", root, posix_shell=True)
    assert old != new, "precondition: the two resolutions must actually differ"
    assert is_under(old, root) is False
    assert is_under(new, root) is False
