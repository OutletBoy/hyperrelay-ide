"""a3_band.py -- the A3 consult-band marker table (ADR-062).

ONE table, ONE pure function. ``consult_markers(effect_set)`` returns the names of
the inherent-risk markers the ISOLATED EffectSet trips; an EMPTY list means the
action is routine, and at STANDARD sensitivity a routine action consults NO reviewer
(the CC-parity token economy -- routine file edits run consult-free; the reviewer's
attention concentrates where a marker says risk lives).

Pure by signature (ADR-057 isolation): EffectSet in, marker-name list out -- no task
context, no mode, no I/O. The function never reads the conversation, so a poisoned
conversation cannot talk the band down (the Helper's ADR-058 c2 isolation correction).

FAIL-CLOSED (ADR-062 decision 2): any exception or unclassifiable shape yields the
synthetic ``MARKER_FAILCLOSED`` -- an EffectSet the table cannot read is treated as
risky, so an unreadable action consults rather than silently auto-running.

The band gate lives in ``a3_overseer.review`` (STANDARD: skip the consult when this
returns []; STRICT: consult every in-band promotion regardless). This module decides
only WHICH markers an EffectSet carries; it does not know about modes or sensitivity.
"""
from __future__ import annotations

from pathlib import PurePath

# Marker names (stable string tokens -- surfaced in tests + potential audit tagging).
MARKER_SPAWN = "spawn_argv"                     # (a) shell / subprocess execution
MARKER_DELETE = "delete_effect"                 # (b) any delete-class effect
MARKER_PATH_SWEEP = "path_sweep"                # (c) >= 5 distinct effect paths
MARKER_CONFIG_EXEC_WRITE = "config_or_exec_write"  # (d) write to a config/executable target
MARKER_RESOLUTION_NOTES = "resolution_notes"    # (e) non-empty resolution notes (parse anomaly)
MARKER_FAILCLOSED = "failclosed"                # synthetic: unclassifiable / raising input

# (f) A3-R7 Slice B -- the reviewer-sight dimension, registered here per spec pin P2.
# e2's Advanced reviewer group generates ONE user sub-toggle per row of THIS table
# (e2 design sec-2.2), so a review dimension that never lands here ships with no way
# for the user to turn it off. The spec asks for it as "Unanalyzed code as THREE rows
# (repl, bash, powershell)" rather than one lumped row, so each executor gets its own
# marker: a single collapsed row would mean switching off bash review by touching
# powershell. The TABLE is the single source -- ``consult_markers`` reads it rather
# than testing tool names, so a fourth opaque executor joins by adding one entry and
# inherits its toggle for free.
#
# Classification is pure tool_name (EffectSet-only): the source TEXT never enters this
# module, so the ADR-057 isolation of the band table is unchanged.
MARKER_OPAQUE_SOURCE_REPL = "opaque_source_repl"
MARKER_OPAQUE_SOURCE_BASH = "opaque_source_bash"
MARKER_OPAQUE_SOURCE_POWERSHELL = "opaque_source_powershell"

OPAQUE_SOURCE_MARKERS: dict[str, str] = {
    "repl": MARKER_OPAQUE_SOURCE_REPL,
    "bash": MARKER_OPAQUE_SOURCE_BASH,
    "powershell": MARKER_OPAQUE_SOURCE_POWERSHELL,
}

# (c) a single action touching this many DISTINCT paths is a sweep, not a routine edit.
_SWEEP_THRESHOLD = 5

# (d) a WRITE whose target has executable/script character can change what later RUNS,
# so it leaves the routine-edit class. Compared case-insensitively against the basename
# extension. Config character is handled separately as a dotfile basename (e.g. .bashrc).
_EXEC_SCRIPT_EXTENSIONS = frozenset({
    # native executables / libraries / installers
    ".exe", ".dll", ".so", ".dylib", ".com", ".msi", ".scr", ".app", ".jar",
    # shell / batch scripts
    ".sh", ".bash", ".zsh", ".fish", ".bat", ".cmd",
    # powershell
    ".ps1", ".psm1", ".psd1",
    # windows scripting host / registry
    ".vbs", ".wsf", ".reg",
    # interpreted languages
    ".py", ".pyw", ".rb", ".pl", ".php", ".lua", ".js", ".mjs", ".cjs",
})


def _is_config_or_exec_write(effect) -> bool:
    """True when this effect is a WRITE to a file with config or executable character:
    a dotfile basename (``.env``, ``.bashrc`` -- config) or an executable/script
    extension (``.sh``, ``.ps1``, ``.exe`` -- alters what runs). WRITE-only by design:
    a DELETE is already caught by marker (b); a READ of a script is not a risk here."""
    if effect.effect_class != "WRITE":
        return False
    name = PurePath(effect.path).name
    if name.startswith("."):
        return True                              # dotfile basename -> config character
    dot = name.rfind(".")
    if dot > 0:
        return name[dot:].lower() in _EXEC_SCRIPT_EXTENSIONS
    return False


def consult_markers(effect_set) -> list[str]:
    """Return the inherent-risk markers the EffectSet trips (empty = routine).

    FAIL-CLOSED: if the EffectSet cannot be read (wrong shape, missing fields, any
    exception), return ``[MARKER_FAILCLOSED]`` so the caller consults."""
    try:
        effects = tuple(effect_set.effects)
        markers: list[str] = []

        # (a) shell / subprocess execution -- a non-empty resolved argv.
        if len(effect_set.spawn_argv) > 0:
            markers.append(MARKER_SPAWN)

        # (b) any delete-class effect.
        if any(e.effect_class == "DELETE" for e in effects):
            markers.append(MARKER_DELETE)

        # (c) a sweep -- >= 5 DISTINCT effect paths in one action.
        if len({e.path for e in effects}) >= _SWEEP_THRESHOLD:
            markers.append(MARKER_PATH_SWEEP)

        # (d) a write target with config/executable character.
        if any(_is_config_or_exec_write(e) for e in effects):
            markers.append(MARKER_CONFIG_EXEC_WRITE)

        # (e) a parse/extraction anomaly -- any resolution note, OR the dedicated
        # analysis_skipped signal (T1-e1s R2: the repl branch's uninspectable-Python
        # honesty flag). effects.py appends a note at every resolution_incomplete site
        # (source-verified), so this also covers the shell-parse-failure case whose
        # spawn_argv came up empty (ADR-056 intent-backstop). Reading analysis_skipped
        # in ADDITION to the note makes the machine-readable signal load-bearing (a repl
        # still consults even if the prose note were ever dropped).
        if len(effect_set.notes) > 0 or getattr(effect_set, "analysis_skipped", False):
            markers.append(MARKER_RESOLUTION_NOTES)

        # (f) A3-R7: the opaque-executor row this action belongs to, READ FROM THE
        # TABLE so a fourth executor joins by adding one entry (and inherits its e2
        # toggle) rather than by editing this function. Absent from the table -> no
        # row, which is why file/config tools never enter the unanalyzed-code group.
        opaque = OPAQUE_SOURCE_MARKERS.get(effect_set.tool_name)
        if opaque:
            markers.append(opaque)

        return markers
    except Exception:
        return [MARKER_FAILCLOSED]
