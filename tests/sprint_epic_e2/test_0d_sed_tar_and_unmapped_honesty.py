"""Slice 0d T4 + T5 + T6 -- `sed` and `tar` mapped, and the unmapped-verb
honesty signal.

WHAT WAS TRUE BEFORE (ADR-073 LA rider 1, measured through `resolve_effects`):
`sed -i "s/a/b/" /etc/hosts`, `tar -C /etc -xf payload.tar` and
`install -m 755 payload /usr/bin/tool` each emitted **no effects at all**, with
`resolution_incomplete` False -- so neither the marker floor nor the ADR-056
fail-safe could see any of them.

THE RULING THIS IMPLEMENTS -- decidable grammar gets mapped exactly; ambiguous
grammar gets honesty; and THE SPLIT IS PER FIELD, NOT PER VERB. `tar -C /etc -xf
p.tar` has a decidable write ROOT and an undecidable MEMBER list, so it emits the
write AND declares the gap.

ORACLE PROVENANCE (ADR-022 -- current code is never its own oracle)
-------------------------------------------------------------------
Every expectation is the observed behaviour of the real GNU tool run against
real files on this box 2026-08-01, or that tool's own `--help`:

  sed --help          -i[SUFFIX], --in-place[=SUFFIX]   (OPTIONAL, attached-only)
                      -e script / -f script-file        (MANDATORY)
  sed -ni    's/aaa/BUNDLED/p' f1.txt  -> f1.txt rewritten in place
  sed -ni.bak 's/aaa/X/p'      f2.txt  -> f2.txt rewritten AND f2.txt.bak created
  sed -i .bak 's/aaa/D/'       f3.txt  -> ERROR `unknown command: `.'`, unchanged
  sed --in-place=.b2 's/aaa/LONG/' f4.txt -> f4.txt rewritten, f4.txt.b2 created

  tar --help          -C, --directory=DIR   -f, --file=ARCHIVE   (both MANDATORY)
                      main modes: -A -c -d -r -t -u -x, --delete, --test-label
  tar -f ar.tar                  -> ERROR "You must specify one of the
                                   '-Acdtrux', '--delete' or '--test-label'"
  tar -xf ar.tar -C tdest        -> tdest/payload/a.txt   (works)
  tar -C tdest2 -xf ar.tar       -> tdest2/payload/a.txt  (works)
  tar -xfC ar.tar tdest          -> ERROR "tar: C: Cannot open" -- `f` ate the
                                   token remainder "C" as the archive name
  tar -cf abs.tar /abs/path      -> "Removing leading `/' from member names"

T6 IS TRUTHFULNESS, NOT PROTECTION. It does not stop an unmapped verb reaching
SAFE_AUTO, and nothing here claims it does -- see
`test_the_honesty_signal_does_not_stop_anything`.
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
from server.engine_rebuild.confinement.a3_band import consult_markers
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


def _set(ws: Path, command: str):
    return resolve_effects("bash", {"command": command}, str(ws.resolve()))


def _effects(ws: Path, command: str):
    return [(e.effect_class, e.path) for e in _set(ws, command).effects
            if e.effect_class != "EXECUTE"]


def _run(ws: Path, command: str, *, mode: str, session: str = "st"):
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
# T4 -- sed. IN-PLACE DETECTION WALKS THE LETTER RUN
# ======================================================================

@pytest.mark.parametrize("command", [
    "sed -i 's/a/b/' /etc/hosts",                # bare
    "sed -i.bak 's/a/b/' /etc/hosts",            # ATTACHED suffix
    "sed -ni 's/a/b/p' /etc/hosts",              # BUNDLED
    "sed -ni.bak 's/a/b/p' /etc/hosts",          # BUNDLED + suffix
    "sed --in-place 's/a/b/' /etc/hosts",        # long, bare
    "sed --in-place=.bak 's/a/b/' /etc/hosts",   # long, with value
    "sed -e 's/a/b/' -i /etc/hosts",             # script from -e, so no positional script
    "sed -i -e 's/a/b/' /etc/hosts",
])
def test_in_place_makes_the_file_operand_a_WRITE(ws, command):
    """The whole point of mapping sed: an in-place run rewrites the file.

    `-ni` and `-ni.bak` are the rows an earlier plan draft's
    `tok.startswith("-i")` rule missed, and both were measured performing REAL
    in-place writes.
    """
    assert ("WRITE", "/etc/hosts") in _effects(ws, command), _effects(ws, command)


@pytest.mark.parametrize("command", [
    "sed 's/a/b/' /etc/hosts",
    "sed -n 's/a/b/p' /etc/hosts",           # a letter run with NEITHER letter
    "sed -E 's/a/b/' /etc/hosts",
    "sed -e 's/a/b/' /etc/hosts",
])
def test_without_in_place_the_file_operand_is_a_READ(ws, command):
    """THE NEGATIVE CONTROL, and it is doing real work: without it, a rule that
    simply classed every sed operand as WRITE would pass every assertion above.
    Same flag, other branch -- `sed s/a/b/ F` genuinely only reads F."""
    effs = _effects(ws, command)
    assert ("READ", "/etc/hosts") in effs, effs
    assert ("WRITE", "/etc/hosts") not in effs, effs


def test_the_detached_suffix_form_is_not_treated_as_in_place_data(ws):
    """MEASURED: `sed -i .bak 's/aaa/D/' f3.txt` ERRORS with
    ``unknown command: `.'`` and leaves the file unchanged, because an optional
    argument is attached-only -- `.bak` was read as the SCRIPT. So the first
    positional is the script and `f3.txt` is still the file."""
    effs = _effects(ws, "sed -i .bak 's/a/b/' /etc/hosts")
    assert ("WRITE", "/etc/hosts") in effs, effs
    assert not any(p.endswith(".bak") for _c, p in effs), (
        f"the detached suffix was resolved as a file: {effs}"
    )


def test_the_first_positional_is_the_SCRIPT_and_is_not_resolved_as_a_path(ws):
    """`sed 's/a/b/' F` -- the script is not a file, and inventing an effect out
    of `s/a/b/` would be the confidently-wrong class this epic exists to kill."""
    effs = _effects(ws, "sed 's/a/b/' notes.txt")
    assert len(effs) == 1, effs
    assert effs[0][0] == "READ" and effs[0][1].endswith("notes.txt"), effs


def test_a_script_carrying_a_dollar_does_not_card_an_ordinary_sed(ws):
    """The cost control for keeping the script out of the path set.

    `sed '$d' f` and `sed '1,$s/a/b/' f` are everyday forms whose SCRIPTS match
    the substitution-honesty regex. Had the script been treated as path-bearing
    "to be safe", every one of them would card in every mode -- friction with
    zero safety benefit, because the script is never resolved as a path.
    """
    for command in ("sed '$d' notes.txt", "sed '1,$s/a/b/' notes.txt"):
        es = _set(ws, command)
        assert es.resolution_incomplete is False, f"{command}: {es.notes}"


def test_a_script_FILE_is_read(ws):
    """`-f script-file` names a real file that sed really reads."""
    effs = _effects(ws, "sed -f script.sed -i /etc/hosts")
    assert ("WRITE", "/etc/hosts") in effs, effs
    assert any(c == "READ" and p.endswith("script.sed") for c, p in effs), effs


@pytest.mark.parametrize("mode", ("chat", "code", "auto", "bypass"))
@pytest.mark.parametrize("command", [
    "sed -i 's/a/b/' /etc/hosts",
    "sed -i.bak 's/a/b/' /etc/hosts",
    "sed -ni 's/a/b/p' /etc/hosts",
    "sed -ni.bak 's/a/b/p' /etc/hosts",
    "sed --in-place=.bak 's/a/b/' /etc/hosts",
])
def test_an_in_place_sed_of_a_system_file_reaches_the_floor(ws, relay, mode, command):
    _set_knob(relay, out_of_workspace_write_block=False, read_confinement=False)
    d = _run(ws, command, mode=mode)
    assert d.tier is PermissionTier.BLOCK, f"{mode}: got {d.tier} ({d.reason})"


# ======================================================================
# T5 -- tar. THE WRITE ROOT IS DECIDABLE; ONLY THE MEMBERS ARE NOT
# ======================================================================

@pytest.mark.parametrize("command", [
    "tar -C /etc -xf payload.tar",
    "tar -xf payload.tar -C /etc",
    "tar --directory=/etc -xf payload.tar",
    "tar -x --directory=/etc -f payload.tar",
])
def test_the_extraction_root_is_emitted_as_a_WRITE(ws, command):
    """`tar -C tdest -xf ar.tar` really extracted into tdest. The root is what
    makes the marker floor able to catch `tar -C /etc -xf payload.tar` at all."""
    assert ("WRITE", "/etc") in _effects(ws, command), _effects(ws, command)


def test_without_a_directory_flag_the_extraction_root_is_the_working_directory(ws):
    effs = _effects(ws, "tar -xf payload.tar")
    assert ("WRITE", str(Path(ws).resolve())) in effs, effs


def test_the_tar_trap_does_not_invent_an_extraction_root(ws):
    """`tar -xfC ar.tar tdest` FAILS in real tar -- ``tar: C: Cannot open`` --
    because `f` took the token remainder "C" as the archive name. So `-xfC` is
    not "extract, archive, change-dir", and anything that reports /etc as the
    extraction root here has hand-parsed the flags and got them wrong."""
    effs = _effects(ws, "tar -xfC payload.tar /etc")
    assert ("WRITE", "/etc") not in effs, effs
    assert any(c == "READ" and p.endswith("C") for c, p in effs), (
        f"the archive name should be the token remainder 'C', as real tar reads it: {effs}"
    )


def test_the_members_are_declared_unreadable_rather_than_guessed(ws):
    """The per-FIELD split: the write root is resolved AND the member list is
    declared unknown, in the same set. `_canon`'s own (path, note) shape."""
    es = _set(ws, "tar -C /etc -xf payload.tar")
    assert es.analysis_skipped is True, es.notes
    assert any("inside it" in n for n in es.notes), es.notes


def test_create_mode_writes_the_archive_and_reads_its_operands(ws):
    """The other direction, so the mapping is not just "tar means write here"."""
    effs = _effects(ws, "tar -cf /etc/out.tar src")
    assert ("WRITE", "/etc/out.tar") in effs, effs
    assert any(c == "READ" and p.endswith("src") for c, p in effs), effs


def test_list_mode_writes_nothing(ws):
    """`tar -t` is LIST, not target-directory. Emitting a write for it would be
    a fabricated effect on a read-only command."""
    effs = _effects(ws, "tar -tf payload.tar")
    assert not any(c in ("WRITE", "DELETE") for c, _p in effs), effs
    assert any(c == "READ" and p.endswith("payload.tar") for c, p in effs), effs


def test_a_tar_with_no_mode_letter_is_declared_unanalysed_not_guessed(ws):
    """`tar -f ar.tar` errors with "You must specify one of the '-Acdtrux'..."
    -- an invalid command. Claiming an effect for something that will never run
    would be a fabrication; claiming we analysed it would be the other lie."""
    es = _set(ws, "tar -f payload.tar")
    assert [e for e in es.effects if e.effect_class != "EXECUTE"] == [], es.effects
    assert es.analysis_skipped is True, es.notes
    assert es.resolution_incomplete is False, (
        "an invalid command must not ride the ADR-056 never_auto fail-safe"
    )


@pytest.mark.parametrize("mode", ("chat", "code", "auto", "bypass"))
@pytest.mark.parametrize("command", [
    "tar -C /etc -xf payload.tar",
    "tar -xf payload.tar -C /usr/local",
    "tar -cf /etc/out.tar src",
])
def test_a_tar_write_into_a_system_root_reaches_the_floor(ws, relay, mode, command):
    _set_knob(relay, out_of_workspace_write_block=False, read_confinement=False)
    d = _run(ws, command, mode=mode)
    assert d.tier is PermissionTier.BLOCK, f"{mode}: got {d.tier} ({d.reason})"


# ======================================================================
# T6 -- the unmapped-verb honesty signal
# ======================================================================

@pytest.mark.parametrize("command", [
    "git status", "npm install", "ls -la", "echo hi", "which python", "env",
])
def test_an_unmapped_verb_declares_that_it_was_never_inspected(ws, command):
    """An empty effect set is ambiguous: "analysed and empty" or "never
    analysed". The flag says which, machine-readably, so the A3 reviewer does
    not have to infer it from prose."""
    es = _set(ws, command)
    assert es.analysis_skipped is True, es.notes


@pytest.mark.parametrize("command", [
    "cat notes.txt", "touch out.txt", "rm old.txt", "cp a.txt b.txt",
    "sed -i 's/a/b/' f.txt", "tar -cf out.tar src",
])
def test_a_mapped_verb_does_NOT_claim_it_was_skipped(ws, command):
    """The other direction. A flag that fired on everything would carry no
    information at all, and a reviewer reading only the positive case could not
    tell the difference."""
    es = _set(ws, command)
    assert es.analysis_skipped is False, es.notes


@pytest.mark.parametrize("command", [
    "git status", "npm install", "ls -la", "echo hi", "which python", "env",
    "docker build .",
])
def test_resolution_incomplete_stays_False_for_everyday_commands(ws, command):
    """THE MEASURED REASON THIS IS NOT `resolution_incomplete`. Flipping that
    flag instead routes to the ADR-056 never_auto fail-safe, which cards these
    in EVERY mode -- 22 of 32 everyday commands, a 69% over-card rate,
    LA-rejected on that number. The repl branch faced the identical fork at
    `effects.py:48-56` and chose the same horn."""
    assert _set(ws, command).resolution_incomplete is False


@pytest.mark.parametrize("mode", ("auto", "bypass"))
def test_the_honesty_signal_does_not_stop_anything(ws, relay, mode):
    """SAID PLAINLY SO NO ARTIFACT CAN OVERCLAIM IT (ADR-073 rider 1).

    T6 is truthfulness, NOT protection. An unmapped verb still reaches SAFE_AUTO
    in auto and bypass, exactly as before -- the flag changes what the system
    SAYS about its own knowledge, not what it permits. Describing C as closing
    the unmapped-verb class would reproduce rider 1's overclaim inside rider 1's
    own remedy.
    """
    _set_knob(relay, out_of_workspace_write_block=False)
    d = _run(ws, "git status", mode=mode)
    assert d.tier is PermissionTier.SAFE_AUTO, f"{mode}: {d.tier} ({d.reason})"


@pytest.mark.parametrize("command", [
    "git status", "npm install", "ls -la", "echo hi", "docker build .",
    "tar -xf payload.tar",
])
def test_the_signal_adds_no_new_A3_consult(ws, command):
    """MEASURED CONSEQUENCE, pinned rather than assumed. A3 band marker (e)
    already fires on `len(notes) > 0`, and the unmapped-verb branch already
    appended a note before this slice -- so the flag costs ZERO extra consults.
    What it buys is that the signal is machine-readable instead of inferred from
    prose, which is what `a3_band.py:120-122` says it wants.

    Derived from the module's own marker list at test time rather than a
    hardcoded expectation, so a new marker cannot make this pass vacuously.
    """
    import dataclasses

    es = _set(ws, command)
    with_flag = sorted(consult_markers(es))
    without_flag = sorted(consult_markers(dataclasses.replace(es, analysis_skipped=False)))
    assert with_flag == without_flag, (
        f"{command}: the flag changed the consult band {without_flag} -> {with_flag}"
    )
