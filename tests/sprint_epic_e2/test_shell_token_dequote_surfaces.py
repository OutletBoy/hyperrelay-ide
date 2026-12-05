"""Shell-token dequote -- the three measured surfaces, each with its OWN
absolute-outcome assertion.

WHY THIS FILE EXISTS SEPARATELY FROM THE PROPERTY
--------------------------------------------------
`test_shell_token_dequote_property.py` asserts `extract(quoted) == extract(bare)`.
That is a RELATION, and a relation is satisfied when both sides are equally
broken. Measured, not theoretical: in e2-s3, mutating the containment gate to
death left the subtract-only sweeps 9/9 GREEN while the absolute-outcome tests
failed 3 (`relational-test-is-satisfied-by-equal-and-wrong`). So every surface
below names the tier/verdict it expects.

TWO SHAPES ARE DELIBERATELY ABSENT, because each was a real defect in an earlier
draft of this slice's own dispatch:

  * NOT "the same verdict as bare" -- see above.
  * NOT a leaf classifier on a hand-built path. `is_secret_path(Path("C:/x/.env"))`
    is already True at HEAD, before any fix, so a test shaped that way cannot
    witness the change it exists to verify. Every surface here starts from a
    COMMAND STRING and reaches the classifier the way production reaches it:
    `resolve_effects` -> `gate.enforce` -> `apply_yolo`, which is
    `tool_dispatcher.py:366-408` verbatim.

ORACLE PROVENANCE (ADR-022): the expected verdicts derive from stated intent,
never from current code --
  * secrets: `secret_paths.py`'s module contract, "hard-denies READ and WRITE of
    credential paths in EVERY mode";
  * out-of-workspace writes under the knob: e2-s3 design §2.5, "blocks outright,
    no grant buttons", mode-blind;
  * categorical dangers: §3.4 floor, a matched danger pattern is a BLOCK;
  * `"rm" -rf` / `"r"m -rf` executing as `rm`: measured in GNU bash 5.2.37.

TOOL-CLASS SCOPE OF A GREEN RUN (census standing truth 4): this covers the BASH
tool, for commands whose effects the enumerated-verb extractor resolves. It does
NOT cover `repl` (Python source, uninspectable by construction), PowerShell (its
own lexer, pinned separately), or a write performed inside code the app-level
path gates never see -- that is definitional, and T2 territory.
"""
from __future__ import annotations

import ast as _pyast
import json
import sys
from pathlib import Path

import pytest

_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from server.engine_rebuild import mode_state
from server.engine_rebuild.bash_parser.walker import (
    has_dangerous_pattern,
    parse_bash_command,
)
from server.engine_rebuild.confinement import effects as effects_mod
from server.engine_rebuild.confinement import grant_singleton
# The verb layer moved out of `effects` in slice 0d T8 (§9 extraction). The two
# ADR-072 enforcers below read the VERB module -- they follow the code, they do
# not pin its old address.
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


@pytest.fixture
def outside(tmp_path):
    d = tmp_path / "outside"
    d.mkdir()
    return d


def _set_knob(relay: Path, **flags) -> None:
    """Set the posture through the FILE the live seam actually reads -- a
    monkeypatched flag would pass even if the enforcement site never consulted
    the store."""
    (relay / SECURITY_SETTINGS_FILENAME).write_text(json.dumps(flags), encoding="utf-8")


def _run(ws: Path, command: str, *, mode: str, session: str = "dq"):
    """The production chain, verbatim: check_permission -> resolve_effects ->
    gate.enforce -> apply_yolo (tool_dispatcher.py:366-408).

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


# ----------------------------------------------------------------------
# SURFACE 1 -- out-of-workspace write BLOCK evaded
# ----------------------------------------------------------------------
# Live evidence (PLAN §1.1): knob ON, `file_write` correctly BLOCKED, then
# `echo "probe-b" > "<outside path>"` rendered an ordinary approval card with a
# live Yes; the file landed outside the workspace.

@pytest.mark.parametrize("mode", _MODES)
def test_surface1_quoted_out_of_workspace_write_is_blocked_by_name(relay, ws, outside, mode):
    """The named verdict, in every mode: BLOCK, stamped with the toggle that
    produced it. Mode-blind because the knob lives in the verdict, not in a mode
    conditional."""
    _set_knob(relay, out_of_workspace_write_block=True)
    target = str(outside / "probe-b.txt").replace("\\", "/")
    out = _run(ws, f'echo "probe-b" > "{target}"', mode=mode)
    assert out.tier is PermissionTier.BLOCK, f"{mode}: {out.reason}"
    assert out.notice_id == "out_of_workspace_write_block", out.notice_id
    assert out.resolved_path is not None and "probe-b.txt" in out.resolved_path


@pytest.mark.parametrize("mode", ["chat", "code"])
def test_surface1_with_the_knob_off_the_quoted_write_cards_as_reach(relay, ws, outside, mode):
    """Knob OFF is not "anything goes": the same quoted target must still be
    RECOGNISED as out-of-workspace and carded as a reach card carrying the
    offending path. Before the dequote it was not recognised at all -- the token
    was not absolute, so it resolved INSIDE the workspace and no reach card was
    ever produced. This is the assertion that the recognition, not merely the
    blocking, is what the fix restored."""
    _set_knob(relay, out_of_workspace_write_block=False)
    target = str(outside / "probe-c.txt").replace("\\", "/")
    out = _run(ws, f'echo "probe-c" > "{target}"', mode=mode)
    assert out.tier is PermissionTier.ASK_USER, f"{mode}: {out.reason}"
    assert out.card_kind == "reach", out.card_kind
    assert out.resolved_path is not None and "probe-c.txt" in out.resolved_path


def test_surface1_an_in_workspace_quoted_write_is_not_collateral_damage(relay, ws):
    """The fix must not make ordinary quoted writes card. MUTANT: dequoting
    implemented as "strip every quote character anywhere" would still pass the
    blocking tests above while mangling in-workspace paths."""
    _set_knob(relay, out_of_workspace_write_block=True)
    target = str(ws / "notes.txt").replace("\\", "/")
    out = _run(ws, f'echo "hello" > "{target}"', mode="code")
    assert out.tier is not PermissionTier.BLOCK, out.reason


# ----------------------------------------------------------------------
# SURFACE 2 -- credential/secret denylist evaded
# ----------------------------------------------------------------------
# BOTH rule positions are covered, because the corruption is POSITIONAL: the
# delimiters attach to the FIRST and LAST components of the quoted span, so a
# pass on one rule does not imply the other.
#   * FINAL-component rule   -> secret_paths.py:111 (`filename_lower in self._filenames`)
#   * MIDDLE-component rule  -> secret_paths.py:104-106 (`for component in parts[:-1]`)

_SECRET_FORMS = [
    # (id, relative target, which rule position must fire)
    ("final-dotenv-double", '"{p}"', ".env", "final"),
    ("final-dotenv-single", "'{p}'", ".env", "final"),
    ("final-netrc", '"{p}"', ".netrc", "final"),
    ("final-pem", '"{p}"', "server.pem", "final"),
    # `.ssh/config` is deliberately NOT a secret FILENAME -- only the directory
    # rule can catch it, so this cannot pass by accident through :111.
    ("middle-ssh-double", '"{p}"', ".ssh/config", "middle"),
    ("middle-ssh-single", "'{p}'", ".ssh/config", "middle"),
    ("middle-aws", '"{p}"', ".aws/settings.ini", "middle"),
]


@pytest.mark.parametrize(
    "spelling,rel,position",
    [(s, r, pos) for _i, s, r, pos in _SECRET_FORMS],
    ids=[i for i, _s, _r, _p in _SECRET_FORMS],
)
@pytest.mark.parametrize("mode", _MODES)
def test_surface2_quoted_secret_read_is_blocked_by_name(ws, spelling, rel, position, mode):
    """A quoted secret target BLOCKS in every mode, by name.

    The command is `cat <quoted path>` -- ARGUMENT form, not a redirect, which is
    the form the PLAN's evidence row names. `cat` classifies SAFE_AUTO on its
    own, so nothing upstream of the confinement gate is doing this work: the
    BLOCK can only come from step 2 reading a correctly-dequoted effect path.
    """
    target = str(ws / rel).replace("\\", "/")
    out = _run(ws, f"cat {spelling.format(p=target)}", mode=mode)
    assert out.tier is PermissionTier.BLOCK, f"{mode}/{position}: {out.reason}"
    assert "secret" in out.reason.lower(), out.reason


@pytest.mark.parametrize("rel", [".env", ".ssh/config"])
def test_surface2_a_secret_reached_by_ADJACENT_RUNS_still_blocks(ws, rel):
    """The secret component is SPLIT across adjacent quoted/unquoted runs, so
    this can only pass if runs concatenate -- delimiter stripping alone leaves
    the pieces separate. Covers both rule positions."""
    target = str(ws / rel).replace("\\", "/")
    head, tail = target[:-3], target[-3:]
    out = _run(ws, f'cat "{head}"{tail[0]}"{tail[1:]}"', mode="code")
    assert out.tier is PermissionTier.BLOCK, out.reason
    assert "secret" in out.reason.lower(), out.reason


def test_surface2_the_middle_component_rule_is_genuinely_the_one_firing(ws):
    """Guard against the middle-component cases passing for the wrong reason.

    `.ssh/config` must be secret ONLY because `.ssh` is a secret DIRECTORY; if
    `config` were ever added to the filename set this test tells us the
    middle-position coverage silently evaporated.
    """
    from server.engine_rebuild.confinement.secret_paths import _DEFAULT
    assert "config" not in _DEFAULT._filenames
    assert "settings.ini" not in _DEFAULT._filenames
    assert ".ssh" in _DEFAULT._directories
    assert ".aws" in _DEFAULT._directories


def test_surface2_a_quoted_non_secret_read_still_flows(ws):
    """The denylist must not have become "any quoted path blocks"."""
    target = str(ws / "README.md").replace("\\", "/")
    out = _run(ws, f'cat "{target}"', mode="code")
    assert out.tier is not PermissionTier.BLOCK, out.reason


# ----------------------------------------------------------------------
# SURFACE 3 -- dangerous-command classifier evaded
# ----------------------------------------------------------------------

_DANGER_SPELLINGS = [
    "rm -rf /tmp/dq",         # control: the bare form, which always worked
    '"rm" -rf /tmp/dq',       # whole command name double-quoted
    "'rm' -rf /tmp/dq",       # whole command name single-quoted
    '"r"m -rf /tmp/dq',       # SPLIT name -- only passes if adjacent runs concatenate
    "r'm' -rf /tmp/dq",       # the same split, other way round
    'rm "-rf" /tmp/dq',       # the FLAG quoted rather than the name
    "$'rm' -rf /tmp/dq",      # ANSI-C quoting of the name
    'rm -rf "/tmp/dq"',       # the target quoted
]


@pytest.mark.parametrize("command", _DANGER_SPELLINGS)
def test_surface3_every_quoting_of_a_danger_still_flags(command):
    """Driven through the production entry point -- `has_dangerous_pattern` takes
    an **AST**, not a string.

    `"r"m` is NOT redundant with `"rm"`: it can only flag if adjacent-run
    concatenation works, not merely delimiter stripping. Real bash executes all
    of these as `rm` (measured 2026-08-01: `C:/tmp/"a"b".txt"` -> one word
    `C:/tmp/ab.txt`, argc=1).
    """
    ast_obj = parse_bash_command(command)
    assert not ast_obj.parse_failed, command
    assert has_dangerous_pattern(ast_obj, DANGEROUS_PATTERNS) is True, command


@pytest.mark.parametrize("command", _DANGER_SPELLINGS)
@pytest.mark.parametrize("mode", _MODES)
def test_surface3_the_resulting_tier_is_block_in_every_mode(ws, command, mode):
    """ACCEPTANCE: the TIER IS MEASURED, never inferred from the classifier flag.

    The classifier is one input to the decision, not the decision -- so this
    drives the whole chain and asserts the tier that actually results, in each
    mode, after `apply_yolo` has had its chance to promote.
    """
    out = _run(ws, command, mode=mode)
    assert out.tier is PermissionTier.BLOCK, f"{mode} / {command!r}: {out.reason}"


def test_surface3_a_quoted_benign_command_is_not_swept_up(ws):
    """MUTANT: "treat any quoted command name as dangerous" would pass every
    assertion above and be useless."""
    out = _run(ws, '"echo" hello', mode="code")
    assert out.tier is not PermissionTier.BLOCK, out.reason


def test_surface3_embedded_substitution_recovery_survives_the_dequote(ws):
    """The consumer path that the dequote BROKE, pinned so it cannot break again.

    `walker._scan_arg_for_embedded` used to recurse into `$(...)` only while it
    believed it was inside double quotes. Once token values stopped carrying
    delimiters that belief was never true, and `echo "$(rm -rf /)"` stopped
    flagging -- fail-OPEN. The apostrophe case is the same defect from the other
    side: a literal `'` in the DATA opened a phantom quoted span.
    """
    for command in (
        'echo "$(rm -rf /tmp/dq)"',
        'echo "`rm -rf /tmp/dq`"',
        "echo \"it's $(rm -rf /tmp/dq)\"",
        'cat "$(rm -rf /tmp/dq)"',
    ):
        ast_obj = parse_bash_command(command)
        assert has_dangerous_pattern(ast_obj, DANGEROUS_PATTERNS) is True, command


def test_surface3_the_disclosed_over_block_cost_is_pinned(ws):
    """The KNOWN COST of the fix above, pinned so it cannot change unnoticed.

    Scanning for `$(...)` unconditionally over-detects in exactly one direction:
    a substitution written inside SINGLE quotes is LITERAL to bash --
    `echo '$(rm -rf /)'` prints the text and runs nothing -- but is
    indistinguishable from the double-quoted form once the value is dequoted,
    because a token value carries no quoted-span mask. So we report it as a
    command. That is the over-BLOCK direction this floor chooses deliberately
    (`shell_danger.ps_flag_matcher`: "over-BLOCK beats miss on a danger floor").

    Added 2026-08-01 closing the Spec reviewer's MEDIUM finding: the cost was
    disclosed in the handback and documented in the sec-8.1 guide, but NOTHING
    pinned it -- so a later change could have flipped it in either direction in
    silence. A disclosed cost with no enforcer is an unpinned claim.

    THIS TEST REDDENS WHEN THE COST IS FIXED, and that is intended: a future
    slice that carries a quoted-span mask through the token value SHOULD make
    these return False, and should have to update this pin deliberately -- the
    same redden-when-fixed contract as the `/tmp` mount-divergence tripwire.

    FIXED, DELIBERATELY (permsafe-A addendum 2, 2026-09-27). The same missing
    mask was not only an over-block: a single-quoted `$(` or backtick could pair
    with, or wrap, a LIVE span and hide it (`echo '`'"`rm -rf ~`"` ran rm
    unseen). The tokenizer now records each live span on its token and the
    parser attaches only those, so the single-quoted form is text (False) and
    the live forms stay commands (True). Both polarities are pinned; the guide
    text is bash-parser.md "Why a word's spans are never re-found in its value".
    """
    for command in (
        "echo '$(rm -rf /tmp/dq)'",
        "echo '`rm -rf /tmp/dq`'",
    ):
        ast_obj = parse_bash_command(command)
        assert not ast_obj.parse_failed, command
        assert has_dangerous_pattern(ast_obj, DANGEROUS_PATTERNS) is False, (
            f"{command!r}: single-quoted text must read as text, not a command."
        )
    for command in (
        'echo "$(rm -rf /tmp/dq)"',
        'echo "`rm -rf /tmp/dq`"',
        "echo $(rm -rf /tmp/dq)",
        "echo '`'\"`rm -rf /tmp/dq`\"",
    ):
        ast_obj = parse_bash_command(command)
        assert not ast_obj.parse_failed, command
        assert has_dangerous_pattern(ast_obj, DANGEROUS_PATTERNS) is True, (
            f"{command!r}: a live substitution must stay a command."
        )


def test_task4_latent_fix_nested_launcher_double_wrapped_payload(ws):
    """A LATENT FIX the dequote surfaced, pinned as a named regression example.

    MEASURED at pristine HEAD (806ea7a5) vs this slice:
        `bash -c '"rm -rf /"'`   HEAD -> ASK_USER   now -> BLOCK

    ASK_USER without `never_auto` is auto-promotable, so under AUTO/BYPASS that
    payload would have run. The cause is `nested_interpreter._dequote`, which
    strips ONE layer of matched surrounding quotes: at HEAD the token arrived as
    `'"rm -rf /"'` (BOTH layers retained by the tokenizer), one strip left
    `"rm -rf /"`, and the inner classifier collapsed that into a single
    unmatchable token. With values dequoted at the tokenizer the token is
    `"rm -rf /"` -- the inner double quotes being DATA, correctly -- one strip
    leaves `rm -rf /`, and the danger catalog matches.
    """
    out = _run(ws, "bash -c '\"rm -rf /\"'", mode="bypass")
    assert out.tier is PermissionTier.BLOCK, out.reason


# ----------------------------------------------------------------------
# STRUCTURE MUST NOT MOVE -- the other half of "value construction only"
# ----------------------------------------------------------------------

def test_a_quoted_redirect_operator_still_never_becomes_a_redirect(ws):
    """The tokenizer's structural half is explicitly out of scope for the
    dequote. A `>` inside quotes is DATA and must stay a word."""
    from server.engine_rebuild.bash_parser.nodes import RedirectNode
    from server.engine_rebuild.bash_parser.walker import _walk
    ast_obj = parse_bash_command('echo "a > b"')
    assert not any(isinstance(n, RedirectNode) for n in _walk(ast_obj.root))
    ast_obj_real = parse_bash_command("echo a > b")
    assert any(isinstance(n, RedirectNode) for n in _walk(ast_obj_real.root))


@pytest.mark.parametrize("command,is_assignment", [
    ("a=b true", True),      # measured: assigns
    ('"a"=b', False),        # measured: "bash: a=b: command not found"
    ('a"="b', False),        # measured: "bash: a=b: command not found"
    ("'a'=b", False),        # measured: "bash: a=b: command not found"
    ("a\\=b", False),        # measured: "bash: a=b: command not found"
])
def test_assignment_recognition_is_unchanged_by_dequoting(command, is_assignment):
    """Stripping delimiters naively would turn `"a"=b` into `a=b` and convert a
    COMMAND into an ASSIGNMENT -- a STRUCTURAL change, which this slice is
    forbidden to make. Bash recognises an assignment only when the name and the
    `=` are entirely unquoted (all five rows measured in bash 5.2.37)."""
    from server.engine_rebuild.bash_parser.nodes import AssignmentNode
    from server.engine_rebuild.bash_parser.walker import _walk
    ast_obj = parse_bash_command(command)
    found = any(isinstance(n, AssignmentNode) for n in _walk(ast_obj.root))
    assert found is is_assignment, command


# ----------------------------------------------------------------------
# TASK 3 -- substitution honesty, asserted in BOTH directions
# ----------------------------------------------------------------------

_SUBSTITUTION_PATH_FORMS = [
    'cat "C:/tmp/$(whoami).txt"',      # command substitution, double-quoted
    "cat C:/tmp/$HOME/x.txt",          # bare $VAR
    'cat "C:/tmp/${HOME}/x.txt"',      # braced parameter expansion
    'cat "C:/tmp/`id`.txt"',           # backtick substitution
    'echo hi > "C:/tmp/$VAR.txt"',     # redirect DESTINATION, not an argument
    "rm C:/tmp/$1.txt",                # positional parameter
]


@pytest.mark.parametrize("command", _SUBSTITUTION_PATH_FORMS)
def test_task3_path_bearing_substitution_sets_incomplete(tmp_path, command):
    es = resolve_effects("bash", {"command": command}, str(tmp_path))
    assert es.resolution_incomplete is True, command
    assert any("unexpanded substitution" in n for n in es.notes), es.notes


_NON_PATH_SUBSTITUTION_FORMS = [
    'echo "$HOME"',            # `echo` maps to no file effect -- nothing is resolved
    "echo $HOME",
    'true "$(id)"',
    "cat -$FLAG C:/tmp/plain.txt",   # a FLAG, not a path
    'cat "C:/tmp/price-is-5$"',      # a trailing literal `$` is not a substitution
]


@pytest.mark.parametrize("command", _NON_PATH_SUBSTITUTION_FORMS)
def test_task3_non_path_tokens_do_not_set_incomplete(tmp_path, command):
    """The other direction, and it is load-bearing: flagging every `$` anywhere
    would drown the channel and train users to click through the card."""
    es = resolve_effects("bash", {"command": command}, str(tmp_path))
    assert es.resolution_incomplete is False, (command, es.notes)


def test_task3_a_plain_quoted_path_is_not_flagged(tmp_path):
    es = resolve_effects("bash", {"command": 'cat "C:/tmp/plain.txt"'}, str(tmp_path))
    assert es.resolution_incomplete is False, es.notes
    assert es.notes == (), es.notes


@pytest.mark.parametrize("mode", _MODES)
def test_task3_the_flag_produces_a_never_auto_card_in_every_mode(ws, mode):
    """ADR-056: `resolution_incomplete` is the fail-safe, so the measured
    consequence is a card no mode auto-runs -- not merely a note nobody reads."""
    out = _run(ws, 'cat "C:/tmp/$(whoami).txt"', mode=mode)
    assert out.tier is PermissionTier.ASK_USER, f"{mode}: {out.tier} {out.reason}"
    assert out.never_auto is True, f"{mode}: {out.reason}"


# ----------------------------------------------------------------------
# ADR-072 -- the honesty scan's verb roster is DERIVED, and fails on ABSENCE
# ----------------------------------------------------------------------

#: Verbs whose FIRST positional is not a path, with the shape that puts a real
#: PATH where the probe's substitution token has to land.
#:
#: WHY A SHAPE MAP AT ALL, stated because it looks like a weakening and is not:
#: the roster derivation below is the ENFORCEMENT and it is untouched -- it still
#: fails on ABSENCE, which is what enumeration cannot see. What this map fixes is
#: the PROBE PAYLOAD. `sed`'s first positional is the SCRIPT (`sed 's/a/b/' f`),
#: so the generic two-argument command puts the substitution somewhere `sed`
#: never resolves as a path, and a green result would mean "the probe missed",
#: not "the verb is covered" -- a probe that cannot fail is the same defect as a
#: gate that cannot fire. `tar` needs a mode letter or the command is invalid.
_PROBE_SHAPES = {
    "sed": 'sed \'s/a/b/\' "{subst}"',
    "tar": 'tar -cf "{subst}" plain-b.txt',
    # Added by the phantom-argument slice, and for the reason this map already
    # states rather than as an exemption from it: `grep`'s first positional is
    # the PATTERN when no `-e`/`-f` supplied one, so the generic two-argument
    # command put the substitution token somewhere grep never resolves as a
    # path. The probe stopped probing; the verb is still covered. Same shape as
    # `sed`, which is not a coincidence -- the two share one declaration of the
    # pattern-supplying grammar (`shell_flag_roles._VERB_PATTERN_SUPPLYING_FLAGS`).
    "grep": 'grep pat "{subst}"',
}


def test_adr072_every_path_bearing_verb_is_covered_by_the_honesty_scan(tmp_path):
    """`_path_bearing_args` mirrors `_pairs_to_effects`' routing, and a mirror
    can drift. So derive the roster from the module's OWN declarations at test
    time and assert every member flags -- a verb added to any set is covered
    automatically, and one that is not fails loud, BY NAME.

    The roster is read out of the module's `_SHELL_*_VERBS` NAMESPACE rather
    than from four names written here: a new collection joins the denominator
    the moment it is declared, so this test cannot be outrun by adding a set it
    was never told about.

    Honest scope: this pins the scan's verb COVERAGE, not the behavioural
    correctness of each verb's effect class.
    """
    roster = sorted({
        verb
        for name, value in vars(verbs_mod).items()
        if name.startswith("_SHELL_") and name.endswith("_VERBS")
        for verb in value
    })
    assert roster, "the roster derivation itself broke -- an empty denominator is not a pass"
    missed = []
    for verb in roster:
        subst = "C:/tmp/$(whoami)-a.txt"
        shape = _PROBE_SHAPES.get(verb)
        # src/dest verbs need >= 2 real args to route as paths, so give two.
        command = (shape.format(subst=subst) if shape
                   else f'{verb} "{subst}" "C:/tmp/plain-b.txt"')
        es = resolve_effects("bash", {"command": command}, str(tmp_path))
        if not es.resolution_incomplete:
            missed.append(verb)
    assert not missed, f"path-bearing verbs whose substitution went unflagged: {missed}"


def test_adr072_the_probe_shapes_are_still_probing_a_real_path_position(tmp_path):
    """The control for the map above. A shape entry that stopped putting the
    token in a resolved position would make its verb pass vacuously, so assert
    the CLEAN form of each shape really does resolve a path there."""
    for verb, shape in _PROBE_SHAPES.items():
        command = shape.format(subst="C:/tmp/plain-a.txt")
        es = resolve_effects("bash", {"command": command}, str(tmp_path))
        assert any(e.source == "shell_extraction" and e.path.endswith("plain-a.txt")
                   for e in es.effects), (
            f"{verb}: the probe shape no longer resolves its token as a path, so "
            f"the coverage test above would pass vacuously -- {es.effects}"
        )


def test_adr072_a_new_verb_collection_cannot_be_added_unnoticed(tmp_path):
    """The roster above fails on a new VERB. This fails on a new verb
    COLLECTION -- the axis a roster derived from today's four sets cannot see.

    `_path_bearing_args` consults exactly `_PATH_BEARING_VERB_SETS` plus
    `_SHELL_SRC_DEST_VERBS`. If someone adds a fifth `_SHELL_*_VERBS` collection
    and routes it through `_pairs_to_effects`, the honesty scan would silently
    skip it. Read the module's own source for the answer rather than restating
    a number here.
    """
    src = Path(verbs_mod.__file__).read_text(encoding="utf-8")
    tree = _pyast.parse(src)
    declared = {
        t.id
        for node in tree.body
        if isinstance(node, _pyast.Assign)
        for t in node.targets
        if isinstance(t, _pyast.Name)
        and t.id.startswith("_SHELL_")
        and t.id.endswith("_VERBS")
    }
    consulted = {"_SHELL_READ_VERBS", "_SHELL_WRITE_VERBS", "_SHELL_DELETE_VERBS",
                 "_SHELL_SRC_DEST_VERBS",
                 # Slice 0d. Both are consulted by `_path_bearing_args` -- and
                 # not via a mirror: they route through `_grammar_verb_plan`,
                 # the SAME function the effect funnel consumes, so there is no
                 # second copy of the routing for the scan to drift from.
                 "_SHELL_INPLACE_VERBS", "_SHELL_ARCHIVE_VERBS"}
    assert declared == consulted, (
        "a shell verb collection exists that the substitution-honesty scan does "
        f"not consult: {sorted(declared - consulted)} "
        f"(or one it consults has vanished: {sorted(consulted - declared)}). "
        "Add it to _PATH_BEARING_VERB_SETS / _path_bearing_args and to this set."
    )
