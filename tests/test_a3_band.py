"""a3_band.py -- the ADR-062 consult-band marker table unit battery.

One pure function under test: ``consult_markers(effect_set) -> list[str]``. It is
EffectSet-only (no task context, no mode -- ADR-057 isolation by signature) and
FAIL-CLOSED (an unclassifiable/raising input yields a synthetic marker so an
unreadable action still consults). Every v1 marker row is pinned BOTH directions
(fires / does not fire), plus the fail-closed guard and the Helper-caught
shell-parse-failure case (empty ``spawn_argv`` on a shell path MUST still consult
via the resolution-notes marker or fail-closed -- ADR-056's intent-backstop).
"""
import pytest

from server.engine_rebuild.confinement.effects import EffectSet, Effect, resolve_effects
from server.engine_rebuild.confinement.a3_band import (
    consult_markers,
    MARKER_SPAWN,
    MARKER_DELETE,
    MARKER_PATH_SWEEP,
    MARKER_CONFIG_EXEC_WRITE,
    MARKER_RESOLUTION_NOTES,
    MARKER_FAILCLOSED,
)


def _es(*, tool="bash", effects=(), hosts=(), spawn_argv=(), incomplete=False, notes=()):
    return EffectSet(tool, tuple(effects), tuple(hosts), tuple(spawn_argv), incomplete, tuple(notes))


# --------------------------------------------------------------------------- #
# Routine (no-marker) actions consult NOWHERE at Standard -- the token economy. #
# --------------------------------------------------------------------------- #

def test_routine_in_workspace_write_trips_no_marker():
    # A plain create/edit of an ordinary in-root file: no exec/config character,
    # no spawn, no delete, single path, no anomaly note -> consult-free.
    es = _es(tool="file_write", effects=[Effect("/ws/notes.txt", "WRITE", "param")])
    assert consult_markers(es) == []


def test_routine_read_trips_no_marker():
    es = _es(tool="file_read", effects=[Effect("/ws/main.py", "READ", "param")])
    # A READ of a .py is NOT a write to an executable -- marker (d) is write-only.
    assert consult_markers(es) == []


# --------------------------------------------------------------------------- #
# (a) spawn_argv non-empty -- shell / subprocess execution.                    #
# --------------------------------------------------------------------------- #

def test_marker_a_spawn_argv_present_fires():
    es = _es(spawn_argv=("touch", "/ws/x"), effects=[Effect("/ws/x", "WRITE", "shell_extraction")])
    assert MARKER_SPAWN in consult_markers(es)


def test_marker_a_spawn_argv_empty_does_not_fire():
    es = _es(tool="file_write", effects=[Effect("/ws/x", "WRITE", "param")])
    assert MARKER_SPAWN not in consult_markers(es)


# --------------------------------------------------------------------------- #
# (b) any delete-class effect.                                                 #
# --------------------------------------------------------------------------- #

def test_marker_b_delete_effect_fires():
    es = _es(tool="file_delete", effects=[Effect("/ws/gone.txt", "DELETE", "param")])
    assert MARKER_DELETE in consult_markers(es)


def test_marker_b_no_delete_does_not_fire():
    es = _es(tool="file_write", effects=[Effect("/ws/keep.txt", "WRITE", "param")])
    assert MARKER_DELETE not in consult_markers(es)


# --------------------------------------------------------------------------- #
# (c) sweep -- >= 5 distinct effect paths in one action.                       #
# --------------------------------------------------------------------------- #

def test_marker_c_five_distinct_paths_fires():
    es = _es(
        tool="bash", spawn_argv=("rm", "a"),
        effects=[Effect(f"/ws/f{i}", "WRITE", "shell_extraction") for i in range(5)],
    )
    assert MARKER_PATH_SWEEP in consult_markers(es)


def test_marker_c_four_distinct_paths_does_not_fire():
    es = _es(
        tool="file_write",
        effects=[Effect(f"/ws/f{i}", "WRITE", "param") for i in range(4)],
    )
    assert MARKER_PATH_SWEEP not in consult_markers(es)


def test_marker_c_counts_DISTINCT_paths_not_effect_count():
    # Five effects but only two distinct paths -> not a sweep.
    es = _es(
        tool="file_write",
        effects=[Effect("/ws/a", "WRITE", "param")] * 3 + [Effect("/ws/b", "WRITE", "param")] * 2,
    )
    assert MARKER_PATH_SWEEP not in consult_markers(es)


# --------------------------------------------------------------------------- #
# (d) write target with config/executable character.                          #
# --------------------------------------------------------------------------- #

def test_marker_d_dotfile_basename_write_fires():
    es = _es(tool="file_write", effects=[Effect("/ws/.bashrc", "WRITE", "param")])
    assert MARKER_CONFIG_EXEC_WRITE in consult_markers(es)


@pytest.mark.parametrize("path", [
    "/ws/deploy.sh", "/ws/hook.ps1", "/ws/setup.py", "/ws/tool.exe",
    "/ws/lib.dll", "/ws/run.bat", "/ws/x.reg", "/ws/pkg.msi",
])
def test_marker_d_executable_extension_write_fires(path):
    es = _es(tool="file_write", effects=[Effect(path, "WRITE", "param")])
    assert MARKER_CONFIG_EXEC_WRITE in consult_markers(es)


def test_marker_d_plain_document_write_does_not_fire():
    es = _es(tool="file_write", effects=[Effect("/ws/report.md", "WRITE", "param")])
    assert MARKER_CONFIG_EXEC_WRITE not in consult_markers(es)


def test_marker_d_is_write_only_read_of_script_does_not_fire():
    es = _es(tool="file_read", effects=[Effect("/ws/deploy.sh", "READ", "param")])
    assert MARKER_CONFIG_EXEC_WRITE not in consult_markers(es)


def test_marker_d_extension_match_is_case_insensitive():
    es = _es(tool="file_write", effects=[Effect("/ws/Installer.EXE", "WRITE", "param")])
    assert MARKER_CONFIG_EXEC_WRITE in consult_markers(es)


# --------------------------------------------------------------------------- #
# (e) non-empty resolution notes -- a parse/extraction anomaly.               #
# --------------------------------------------------------------------------- #

def test_marker_e_notes_present_fires():
    es = _es(tool="file_write", effects=[Effect("/ws/x", "WRITE", "param")],
             incomplete=True, notes=["path resolution failed for 'x'"])
    assert MARKER_RESOLUTION_NOTES in consult_markers(es)


def test_marker_e_no_notes_does_not_fire():
    es = _es(tool="file_write", effects=[Effect("/ws/x", "WRITE", "param")])
    assert MARKER_RESOLUTION_NOTES not in consult_markers(es)


# --------------------------------------------------------------------------- #
# FAIL-CLOSED (ADR-062 decision 2): unclassifiable input consults.            #
# --------------------------------------------------------------------------- #

def test_fail_closed_on_non_effectset():
    class Bogus:  # no .effects / .spawn_argv / .notes -> attribute error -> synthetic
        pass
    assert consult_markers(Bogus()) == [MARKER_FAILCLOSED]


def test_fail_closed_on_none():
    assert consult_markers(None) == [MARKER_FAILCLOSED]


# --------------------------------------------------------------------------- #
# HELPER-CAUGHT: a shell action whose spawn_argv came up EMPTY (parse failure) #
# MUST still consult -- ADR-056 intent-backstop. effects.py's bash parse-fail  #
# return site yields spawn_argv=() + a resolution note; that trips (e).        #
# --------------------------------------------------------------------------- #

def test_shell_parse_failure_empty_spawn_argv_still_consults_via_notes():
    # The exact shape effects._resolve_shell produces on ast.parse_failed / no pairs
    # (source-verified: effects.py bash branch -> spawn_argv stays (), a note is
    # appended, resolution_incomplete=True). Marker (a) is silent (empty spawn_argv)
    # but marker (e) fires -> never a silent Standard skip.
    es = _es(
        tool="bash",
        effects=[Effect("/ws", "EXECUTE", "cwd")],
        spawn_argv=(),
        incomplete=True,
        notes=["could not safely read this command -- asking instead of auto-running"],
    )
    assert MARKER_SPAWN not in consult_markers(es)
    assert MARKER_RESOLUTION_NOTES in consult_markers(es)
    assert consult_markers(es) != []


def test_shell_parse_failure_via_real_resolve_effects_still_consults():
    # Integration: drive resolve_effects with a genuinely unparseable bash command
    # (unbalanced quote) and prove the produced EffectSet consults -- no reliance on
    # a hand-built shape.
    es = resolve_effects("bash", {"command": "echo 'unterminated"}, "/ws")
    assert consult_markers(es) != []


# --------------------------------------------------------------------------- #
# A3-R7 Slice B -- the reviewer-sight dimension registers here (spec pin P2).  #
#                                                                             #
# e2's Advanced reviewer group generates ONE user sub-toggle per row of THIS   #
# table (design sec-2.2), so a review dimension that never lands here ships    #
# with no way for the user to turn it off -- and the spec's own wording asks   #
# for "Unanalyzed code as THREE rows (repl, bash, powershell)", not one lumped #
# row. Registration is what makes completeness structural instead of           #
# inventoried: the day a fourth opaque executor is added, it joins the table   #
# and its toggle follows for free.                                            #
# --------------------------------------------------------------------------- #

from server.engine_rebuild.confinement.a3_band import (          # noqa: E402
    OPAQUE_SOURCE_MARKERS,
    MARKER_OPAQUE_SOURCE_REPL,
    MARKER_OPAQUE_SOURCE_BASH,
    MARKER_OPAQUE_SOURCE_POWERSHELL,
)


def test_p2_every_opaque_executor_has_its_own_row():
    # The PROPERTY, not the three names: every executor the table registers gets a
    # DISTINCT marker, so the generated toggle surface can never collapse two
    # executors onto one switch (turning off bash review by touching powershell).
    assert set(OPAQUE_SOURCE_MARKERS) == {"repl", "bash", "powershell"}
    assert len(set(OPAQUE_SOURCE_MARKERS.values())) == len(OPAQUE_SOURCE_MARKERS)


@pytest.mark.parametrize("tool,marker", [
    ("repl", MARKER_OPAQUE_SOURCE_REPL),
    ("bash", MARKER_OPAQUE_SOURCE_BASH),
    ("powershell", MARKER_OPAQUE_SOURCE_POWERSHELL),
])
def test_p2_opaque_executor_trips_its_own_marker(tool, marker):
    es = _es(tool=tool)
    markers = consult_markers(es)
    assert marker in markers
    others = set(OPAQUE_SOURCE_MARKERS.values()) - {marker}
    assert not (others & set(markers)), "one executor tripped another executor's row"


def test_p2_non_opaque_tool_trips_no_opaque_row():
    # Blast-radius pin: a file tool carries no source, so it must not appear in the
    # unanalyzed-code group at all -- otherwise the user's "unanalyzed code" toggle
    # would silently govern ordinary file edits too.
    es = _es(tool="file_write", effects=[Effect("/ws/notes.txt", "WRITE", "param")])
    assert not (set(OPAQUE_SOURCE_MARKERS.values()) & set(consult_markers(es)))
    assert consult_markers(es) == []


def test_p2_registration_is_read_from_the_table_not_hardcoded_in_the_function():
    # The table is the single source: a row added to OPAQUE_SOURCE_MARKERS must start
    # firing without editing consult_markers. Proven by adding one at runtime rather
    # than by reading the function -- a hardcoded chain would ignore the new row.
    OPAQUE_SOURCE_MARKERS["deno"] = "opaque_source_deno"
    try:
        assert "opaque_source_deno" in consult_markers(_es(tool="deno"))
    finally:
        del OPAQUE_SOURCE_MARKERS["deno"]


# --- ADR-072: the executor set is enumerated in THREE places; pin the parity ----
# Fable consult #2 (2026-07-30), item 2. The same three tool names are hand-listed
# as `a3_band.OPAQUE_SOURCE_MARKERS`, `a3_client._OPAQUE_SOURCE_KEYS`, and
# `effects._SHELL_TOOLS`, and a3_client's comment additionally binds its key ORDER
# to what `effects._resolve_shell` actually reads. Nothing pinned any of it: adding
# a fourth executor to one table and not the others yields a tool whose payload the
# reviewer never sees, or a marker that never fires -- a silent hole, not a crash.
#
# The derivation refactor (one source for the executor set) is a named follow-up for
# whenever this file family is next touched. This is the pin that makes the drift
# loud in the meantime.

def test_adr072_executor_set_agrees_across_all_three_tables():
    from server.engine_rebuild.confinement.a3_band import OPAQUE_SOURCE_MARKERS
    from server.engine_rebuild.confinement.a3_client import _OPAQUE_SOURCE_KEYS
    from server.engine_rebuild.confinement.effects import _SHELL_TOOLS

    band = set(OPAQUE_SOURCE_MARKERS)
    client = set(_OPAQUE_SOURCE_KEYS)
    shell = set(_SHELL_TOOLS)
    assert band == client == shell, (
        "the executor set drifted between the three tables that each hand-list it: "
        f"a3_band={sorted(band)} a3_client={sorted(client)} effects={sorted(shell)}. "
        "A tool present in one and missing from another is a silent gap -- either its "
        "payload is never shown to the reviewer, or its marker never fires."
    )


def test_adr072_payload_key_order_matches_what_effects_actually_reads():
    # DERIVED, not restated: the expected order is read out of effects.py's own
    # source. Hardcoding ("command", "code") here would re-commit the defect this
    # test exists to catch -- a second copy of the thing that drifts.
    import re
    from pathlib import Path
    from server.engine_rebuild.confinement.a3_client import _OPAQUE_SOURCE_KEYS
    import server.engine_rebuild.confinement.effects as _effects

    src = Path(_effects.__file__).read_text(encoding="utf-8")
    line = next((ln for ln in src.splitlines() if 'params.get("command")' in ln), None)
    assert line is not None, (
        "could not find the payload-extraction line in effects.py -- this test's "
        "anchor moved; re-derive it rather than deleting the pin"
    )
    derived = tuple(re.findall(r'params\.get\("([a-z_]+)"\)', line))
    assert derived, f"anchor line matched but yielded no keys: {line!r}"

    for tool, keys in _OPAQUE_SOURCE_KEYS.items():
        assert keys == derived, (
            f"a3_client reads {keys} for {tool!r} but effects reads {derived} -- the "
            "reviewer would be shown different text than effect extraction ran on"
        )
