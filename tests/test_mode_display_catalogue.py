"""Mode-rename pass (ADR-059 decisions 1+2) -- display-catalogue tripwires.

Oracle: docs/superpowers/architecture-decision-ledger.md ADR-059 (group
membership + benefit-subtitle intents are LA-ratified requirements) +
docs/superpowers/plans/2026-07-20-mode-rename-pass-FIRE.md. The engine mode ids
are UNTOUCHED (mode_policy.py is the canonical vocabulary); this is a
DISPLAY-LAYER contract only.

All Tier B (static-text source-introspection) + one backend-derived alias read.
No DOM execution; live behavioral verification is the LA-fired smoke.

The ALIAS TRAP is the load-bearing invariant these tests guard: the frontend
wire/state id is 'semiauto' (no underscore); the backend aliases it to canonical
'semi_auto' (mode_policy._LEGACY_ALIASES). Coverage of the 9 canonical modes is
checked THROUGH that alias -- NEVER by literal-equality against mode_policy, which
would tempt a rename of the 'semiauto' key that breaks the wire.
"""
import re
from pathlib import Path

from server.engine_rebuild import mode_policy

REPO_ROOT = Path(__file__).resolve().parents[1]
CATALOGUE_JS = REPO_ROOT / "js" / "services" / "mode-catalogue.js"
INTERACTION_JS = REPO_ROOT / "js" / "services" / "interaction-mode.js"

CANONICAL = list(mode_policy.CANONICAL_MODES)

# The ONE display alias, DERIVED from the backend map (single source): the frontend
# ships 'semiauto' for canonical 'semi_auto'. orchestra->code is a RETIRED *inbound*
# legacy alias (old persisted values), NOT a display mapping, so it is excluded here.
_SEMI_FRONTEND = next(
    (fe for fe, canon in mode_policy._LEGACY_ALIASES.items() if canon == "semi_auto"),
    "semi_auto",
)


def _frontend_key(canonical):
    """Canonical mode id -> its FRONTEND catalogue key (identity except semi_auto)."""
    return _SEMI_FRONTEND if canonical == "semi_auto" else canonical


def _cat():
    return CATALOGUE_JS.read_text(encoding="utf-8")


def _interaction():
    return INTERACTION_JS.read_text(encoding="utf-8")


def _mode_block(cat, frontend_id):
    """The catalogue object-literal text for one mode (its `id:` up to the next row)."""
    i = cat.find(f"id: '{frontend_id}'")
    if i == -1:
        return None
    nxt = cat.find("{ id: '", i + 1)
    return cat[i: nxt if nxt != -1 else i + 400]


def _valid_mode_array(js):
    m = re.search(r"_isValidInteractionMode\(mode\)\s*\{.*?return\s*(\[.*?\])", js, re.S)
    assert m, "could not locate the _isValidInteractionMode valid-id array."
    return m.group(1)


# ============================================================================
# T4 (a) -- all 9 canonical modes covered THROUGH the alias map
# ============================================================================

def test_all_canonical_modes_covered_via_alias():
    cat = _cat()
    for canonical in CANONICAL:
        fe = _frontend_key(canonical)
        assert (f"id: '{fe}'" in cat) or (f'id: "{fe}"' in cat), (
            f"mode-catalogue.js MUST carry display metadata for canonical "
            f"{canonical!r} via its frontend id {fe!r} (through the alias map).")


def test_semi_auto_keyed_by_frontend_id_not_canonical():
    # The wire-breaking form must NEVER appear: keying semi_auto by the canonical
    # 'semi_auto' would break bootstrap/state/shortcuts/the ack key (the alias trap).
    cat = _cat()
    assert "id: 'semi_auto'" not in cat and 'id: "semi_auto"' not in cat, (
        "mode-catalogue.js MUST key semi_auto by the FRONTEND id 'semiauto' "
        "(no underscore); the canonical 'semi_auto' id must NOT be the key.")
    # And the row records the canonical id for reference (documents the alias).
    block = _mode_block(cat, "semiauto")
    assert block and "canonical: 'semi_auto'" in block, (
        "the 'semiauto' row MUST record canonical: 'semi_auto' (documents the alias).")


# ============================================================================
# T4 (b) -- heartbeat is PARKED: present-in-metadata AND absent-from-render
# ============================================================================

def test_heartbeat_parked_metadata_present_render_absent():
    cat = _cat()
    block = _mode_block(cat, "heartbeat")
    assert block is not None, (
        "heartbeat MUST carry lookup metadata (parked-mode completeness, ADR-059).")
    assert "rendered: false" in block, (
        "heartbeat MUST be PARKED (rendered: false) -- metadata present, kept OUT of the render.")
    # The render roster (getModes) MUST exclude parked modes so heartbeat never paints.
    assert "function getModes" in cat, "catalogue MUST expose getModes (the render roster)."
    assert "rendered !== false" in cat, (
        "getModes MUST filter out parked (rendered:false) modes from the render roster.")


# ============================================================================
# T4 (c) -- the frontend 'semiauto' key literal still exists (rename tripwire)
# ============================================================================

def test_semiauto_frontend_key_literal_intact():
    cat = _cat()
    assert "id: 'semiauto'" in cat, (
        "the FRONTEND wire id 'semiauto' (no underscore) MUST remain the catalogue key -- "
        "bootstrap/state/interaction-mode/auto-pilot + the ack key all use it; renaming "
        "it to 'semi_auto' would break the wire the tripwire exists to protect.")


# ============================================================================
# T4 (d) -- groups are exactly {talk, build, autonomous} with ADR-059 memberships
# ============================================================================

# Live (rendered) memberships per ADR-059 decision 1. heartbeat is parked
# (metadata-only, group 'autonomous') so it is excluded from the RENDER memberships.
LIVE_GROUP_MEMBERS = {
    "talk": ["strict_chat", "web_chat", "chat"],
    "build": ["plan", "code", "semiauto"],
    "autonomous": ["auto", "bypass"],
}


def test_groups_are_the_three_adr059_bands():
    cat = _cat()
    groups = set(re.findall(r"group:\s*'(\w+)'", cat))
    assert groups == {"talk", "build", "autonomous"}, (
        f"catalogue groups MUST be EXACTLY talk/build/autonomous (ADR-059); found {groups!r}.")


def test_live_modes_sit_in_their_adr059_group():
    cat = _cat()
    for grp, ids in LIVE_GROUP_MEMBERS.items():
        for mid in ids:
            block = _mode_block(cat, mid)
            assert block is not None, f"catalogue missing live mode {mid!r}."
            assert f"group: '{grp}'" in block, (
                f"{mid!r} MUST sit in group {grp!r} (ADR-059 decision 1).")


def test_heartbeat_group_is_autonomous():
    # Parked, but its lookup metadata still belongs to the Autonomous band (ADR-059).
    block = _mode_block(_cat(), "heartbeat")
    assert block and "group: 'autonomous'" in block, (
        "heartbeat's parked metadata MUST record group 'autonomous' (ADR-059).")


# ============================================================================
# T4 (e) -- wire-contract: interaction-mode.js sends the FRONTEND ids
# ============================================================================

def test_wire_persists_and_pushes_frontend_id():
    js = _interaction()
    assert "localStorage.setItem('hyperrelay_interaction_mode', mode)" in js, (
        "the commit funnel MUST persist the FRONTEND mode id verbatim (wire contract).")
    # C2-RCA (2026-07-20): the live push's identity arg widened from a bare
    # _liveSessionId to a { sessionId, chat, agentId } object (the mid-stream
    # mode-switch id-unification fix -- see
    # tests/sprint_c2/test_g_r3_midstream_mode_id_unification.py), so the wire
    # guard now matches THROUGH the identity object rather than a bare first
    # arg. The invariant is unchanged: `mode` (not a transformed/canonical
    # variant) MUST be the literal second positional arg on the wire.
    assert re.search(r"rebuildStreamClient\.setMode\(\s*\{[^}]*\},\s*mode\b", js), (
        "the live set-mode push MUST send the FRONTEND mode id (unmodified `mode`) "
        "as the second positional argument to setMode(...) on the wire.")


def test_valid_gate_keys_on_frontend_semiauto():
    arr = _valid_mode_array(_interaction())
    assert "'semiauto'" in arr, (
        "_isValidInteractionMode MUST accept the FRONTEND 'semiauto'.")
    assert "'semi_auto'" not in arr, (
        "_isValidInteractionMode MUST NOT use the canonical 'semi_auto' (wire is the frontend id).")


# ============================================================================
# Orchestra de-listing (LA 2026-07-20): NO catalogue metadata + off the valid list
# ============================================================================

def test_orchestra_delisted_everywhere():
    cat = _cat()
    assert "id: 'orchestra'" not in cat and 'id: "orchestra"' not in cat, (
        "orchestra is RETIRED (LA 2026-07-20) -- it MUST carry NO catalogue metadata.")
    arr = _valid_mode_array(_interaction())
    assert "'orchestra'" not in arr, (
        "orchestra MUST be de-listed from _isValidInteractionMode (rename pass).")


# ============================================================================
# Rename-CQ N3 fold (2026-07-20): validity-gate <-> rendered-roster sync tripwire
# ============================================================================

def test_valid_mode_gate_matches_rendered_catalogue():
    """_isValidInteractionMode's hardcoded id array and the catalogue's rendered
    roster are two independently-maintained lists (pre-existing shape) -- nothing
    structural keeps them in sync. This tripwire fails the moment they drift: a
    mode on one list but not the other is either un-selectable (catalogue only)
    or invisible-but-valid (gate only)."""
    cat = _cat()
    ids = re.findall(r"\{ id: '(\w+)'", cat)
    rendered = sorted(
        i for i in ids if "rendered: false" not in (_mode_block(cat, i) or "")
    )
    valid = sorted(re.findall(r"'(\w+)'", _valid_mode_array(_interaction())))
    assert valid == rendered, (
        f"validity gate {valid} != rendered catalogue roster {rendered} -- the two "
        "lists drifted; sync _isValidInteractionMode with mode-catalogue.js.")
