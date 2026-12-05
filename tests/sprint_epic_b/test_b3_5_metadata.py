"""B3.5-i -- metadata-through-layer parity enforcer.

Runs PRE-DELETION while BOTH truths are alive (old catalog tables + the
capability layer). Proves the re-pointed catalog views reproduce the OLD
getters BYTE-IDENTICALLY for the two strict-== metadata fields
(display_name / knowledge_cutoff), and pins the INTENDED get_context_window
widening (R3 delta-1, adopt-layer -- Option A) with explicit tripwires.

Oracle provenance (ADR-022 -- current code is NEVER the oracle): the
strict-== expectations are frozen in ``b3_5_metadata_oracle.json``, captured
from a PRE-CHANGE run of the old getters before any view landed. The
get_context_window deltas name THIS dispatch (the B3.5 DESIGN-REFRESH ADDENDUM
R3, LA-ratified Option A) as their oracle -- they are NOT ==-to-old because
old was a coverage gap (exact-else-flat-128000), not a correct value.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from server.engine_rebuild.capabilities import resolve
from server.engine_rebuild.catalog import (
    get_context_window,
    get_knowledge_cutoff,
    get_marketing_name,
)

_ORACLE = json.loads(
    (Path(__file__).parent / "b3_5_metadata_oracle.json").read_text(encoding="utf-8")
)


# ---------------------------------------------------------------------------
# (A) resolve()-level wiring -- the seam 2.3b extends (match_manifest.meta ->
#     CapabilityProfile.display_name / .knowledge_cutoff). RED before wiring
#     (both fields resolved '' for every model -- entry metadata was dead data).
# ---------------------------------------------------------------------------

def _profile(model_id: str):
    return resolve(model_id, {"model": model_id})


def test_resolve_exact_entry_surfaces_both_metadata_fields():
    """An EXACT manifest entry populates display_name AND knowledge_cutoff."""
    p = _profile("gemini-3.5-flash")
    assert p.display_name == _ORACLE["gemini-3.5-flash"]["marketing_name"]
    assert p.knowledge_cutoff == _ORACLE["gemini-3.5-flash"]["knowledge_cutoff"]
    assert p.knowledge_cutoff == "January 2025"  # explicit anchor


def test_resolve_prefix_match_echoes_no_display_name_and_no_cutoff():
    """display_name is EXACT-ONLY: a PREFIX match must NOT leak the prefix
    entry's marketing name (claude-opus-4-9 must not become 'Claude Opus 4').
    knowledge_cutoff follows the same rule since modelsense-floor attempt 2:
    only the model's own row (or its snapshot's parent) states it, so a
    neighbour's cutoff is not claimed for an unknown id. (Exemplar evolved
    claude-opus-4-8 -> claude-opus-4-9 at B4-ii R6, LA-ratified 2026-07-11:
    -4-9 is the still-unprofiled sibling.)"""
    p = _profile("claude-opus-4-9")  # unprofiled; nearest row claude-opus-4
    assert p.display_name == ""  # anti-leak: resolver leaves it empty on a prefix match
    assert p.knowledge_cutoff == ""  # not claude-opus-4's "April 2025"


def test_resolve_unknown_id_leaves_both_metadata_empty():
    p = _profile("mystery-model-x")
    assert p.display_name == ""
    assert p.knowledge_cutoff == ""


# ---------------------------------------------------------------------------
# (B) VIEW PARITY -- catalog getters (now views over resolve()) must equal the
#     frozen pre-change oracle BYTE-IDENTICALLY. Metadata is NOT widenable.
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("model_id", sorted(_ORACLE))
def test_view_marketing_name_byte_identical_to_frozen_oracle(model_id):
    assert get_marketing_name(model_id) == _ORACLE[model_id]["marketing_name"]


@pytest.mark.parametrize("model_id", sorted(_ORACLE))
def test_view_knowledge_cutoff_byte_identical_to_frozen_oracle(model_id):
    expected = _ORACLE[model_id]["knowledge_cutoff"]  # may be None
    assert get_knowledge_cutoff(model_id) == expected


# ---------------------------------------------------------------------------
# (C) get_context_window DELTA TRIPWIRES -- R3 delta-1 (adopt-layer, Option A).
#     NOT in the ==-oracle set: old was exact-else-FLAT-128000 (a gap); the view
#     adopts the family-widened layer value. Oracle = B3.5 ADDENDUM R3.
# ---------------------------------------------------------------------------

def test_context_window_widens_opus_4_8_to_family_value():
    # old (flat gap): 128000 -> new (family-widened via claude-opus-4 entry): 200000
    assert get_context_window("claude-opus-4-8") == 200_000


def test_context_window_widens_gemini_3_flash_preview_to_family_value():
    # old (flat gap): 128000 -> new (family-widened via gemini-3-flash entry): 1_000_000
    assert get_context_window("gemini-3-flash-preview") == 1_000_000


def test_context_window_unknown_id_yields_floor_not_crash():
    # no manifest match -> conservative floor (spec Sec 6), never a crash
    assert get_context_window("mystery-model-x") == 128_000


# ---------------------------------------------------------------------------
# (D) VERTEX FALLBACK PARITY (B3.5-i CQ fix) -- the get_marketing_name echo
#     fallback must STRIP the Vertex prefix, mirroring the OLD getter (which
#     stripped BEFORE the template echo). A NON-EXACT Vertex id (prefix present,
#     not a manifest entry) is the uncovered path: the existing Vertex row uses
#     gemini-3.5-flash (an EXACT entry -> display_name surfaces, fallback never
#     hit). This is the plug-and-play-unprofiled-Vertex-model class the spine
#     serves. Mutant: reverting the fix to ``or model_id`` fails this test.
# ---------------------------------------------------------------------------

def test_vertex_nonexact_marketing_name_echoes_bare_id_not_prefixed():
    vid = "publishers/google/models/totally-unknown-model"
    assert get_marketing_name(vid) == "totally-unknown-model"


def test_vertex_nonexact_knowledge_cutoff_is_none():
    # knowledge_cutoff has no id-echo fallback (-> None), so no prefix-leak analogue
    assert get_knowledge_cutoff("publishers/google/models/totally-unknown-model") is None
