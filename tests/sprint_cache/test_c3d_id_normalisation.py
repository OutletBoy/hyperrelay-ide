"""C3 Task D1 -- model-id normalisation before manifest lookup.

THE DEFECT CLASS.  Anthropic model versions circulate in two spellings --
dotted (``claude-opus-4.8``, how docs prose writes them) and hyphenated
(``claude-opus-4-8``, the API's canonical id form).  The manifest lookup
compared raw lowercase strings, so each spelling resolved its own row or fell
through to a PREFIX row.  The 79509feb incident patched one instance by
ADDING an entry; by the time of this slice the manifest carried FOUR
dotted/hyphenated duplicate pairs (opus 4.6/4.7/4.8, sonnet 4.6) -- identical
today, and one doc-correction away from silently disagreeing, with the winner
decided by which spelling a caller happens to use.

THE FIX (treats the CLASS, not the instance):
  * ``match_manifest`` normalises BOTH sides ('.' -> '-') before comparing,
    for exact and prefix matching alike, so every spelling of one model
    resolves one row;
  * the duplicate rows are deleted -- the canonical hyphenated spelling
    stays where a pair existed (dotted-only rows stay dotted; normalisation
    makes them reachable either way);
  * ``load_manifest`` FAILS LOUD if two keys normalise identically, so the
    duplicate-pair state can never be re-introduced (the module's stated
    fails-loud philosophy applied to its own data);
  * ``ManifestEntryMatch`` carries ``exact`` computed where the match
    happens, replacing the resolver's own raw-string re-comparison (which
    would have disagreed with normalised matching for cross-spelling hits).

THE claude-opus-4-9 QUESTION (asked by the dispatch, answered honestly):
normalisation does NOT close the prefix-inheritance gap.  A future
``claude-opus-4-9`` has no exact row in any spelling; it inherits
``thinking_budget_control=true`` from the versioned ``claude-opus-4`` prefix
row WITH manifest provenance, so the declaration guards (which enumerate
existing entries) cannot see it.  Closing it BEHAVIORALLY (exact-only axis)
would be wrong: 4.x siblings are extended-only, so flipping an undeclared
one to False would route it to the adaptive substitute the provider 400s on.
What closes is the SILENCE: the resolver now ANNOUNCES (once per model per
process) when this axis arrives by prefix inheritance -- the floor
self-check philosophy, a wrong-guess model announces itself.
"""
from __future__ import annotations

import json
import logging

import pytest

from server.engine_rebuild.capabilities.manifest import (
    Manifest,
    load_manifest,
    match_manifest,
)

#: A relay dir that cannot exist, so resolution reads an EMPTY live layer
#: (the C2-T NO_LIVE_CACHE precedent -- keeps these machine-independent).
NO_LIVE_CACHE = "./__c3d_no_such_relay_dir__"


@pytest.fixture(autouse=True)
def _fresh_inheritance_latch():
    """The prefix-inheritance announcement is latched once per model per
    process; reset per test or pass/fail depends on execution order."""
    from server.engine_rebuild.capabilities import resolver

    resolver.reset_prefix_inheritance_warned()
    yield
    resolver.reset_prefix_inheritance_warned()


def _synthetic(entries: dict) -> Manifest:
    return Manifest(version=1, entries=entries)


# ===========================================================================
# match_manifest -- spelling-invariant lookup
# ===========================================================================

def test_dotted_and_hyphenated_spellings_resolve_the_same_entry():
    """One model, one row, regardless of which spelling either side uses."""
    manifest = _synthetic({
        "m-opus-4.5": {"axes": {"thinking_supported": True}},
        "m-haiku-4-5": {"axes": {"thinking_supported": False}},
    })

    for query in ("m-opus-4.5", "m-opus-4-5"):
        match = match_manifest(manifest, query)
        assert match.matched_key == "m-opus-4.5", (
            f"query {query!r} did not reach the dotted-only row; each "
            f"spelling is resolving its own world again"
        )

    for query in ("m-haiku-4-5", "m-haiku-4.5"):
        match = match_manifest(manifest, query)
        assert match.matched_key == "m-haiku-4-5", (
            f"query {query!r} did not reach the hyphenated-only row"
        )


def test_prefix_matching_is_also_spelling_invariant():
    """The fallback path normalises too -- a dotted query must reach a
    hyphenated prefix row, or the class fix is half-applied.

    The query shape is the realistic one: a full model id in the dotted
    spelling with a release-date suffix (``m-opus-4.8-20260801``), against
    the hyphenated full-id row (``m-opus-4-8``).  Raw comparison misses this
    (the '.' sits INSIDE the prefix span); a dot placed after the prefix
    boundary would pass by accident and prove nothing."""
    manifest = _synthetic({
        "m-opus-4-8": {"axes": {"thinking_supported": True}},
        "m-opus-4": {"axes": {"thinking_supported": True}},
    })

    match = match_manifest(manifest, "m-opus-4.8-20260801")
    assert match.matched_key == "m-opus-4-8", (
        "the dotted-spelled query missed the hyphenated full-id prefix row; "
        "prefix matching still compares raw spellings (or longest-prefix "
        "selection broke: m-opus-4 also matches, but shorter)"
    )
    assert match.exact is False


def test_exact_flag_is_computed_where_the_match_happens():
    """``exact`` must come from match_manifest itself.  The resolver used to
    re-derive it by raw string comparison, which disagrees with normalised
    matching exactly on the cross-spelling hits this slice creates."""
    manifest = _synthetic({
        "m-opus-4.5": {"axes": {}},
        "m-opus-4": {"axes": {}},
    })

    assert match_manifest(manifest, "m-opus-4-5").exact is True, (
        "a cross-spelling exact hit reported exact=False; every consumer "
        "with exact-only semantics (display_name) silently degrades"
    )
    assert match_manifest(manifest, "m-opus-4-7").exact is False, (
        "a prefix hit reported exact=True"
    )
    assert match_manifest(manifest, "unrelated").exact is False


# ===========================================================================
# load_manifest -- the duplicate-pair state can never come back
# ===========================================================================

def test_manifest_rejects_spelling_collisions_loudly(tmp_path):
    """Two keys that normalise identically are ONE model with two rows --
    identical today, one doc-correction away from disagreeing, winner chosen
    by caller spelling.  Fails loud per the module's own philosophy."""
    p = tmp_path / "manifest.json"
    p.write_text(json.dumps({
        "version": 1,
        "entries": {
            "m-opus-4.6": {"axes": {}},
            "m-opus-4-6": {"axes": {}},
        },
    }), encoding="utf-8")

    with pytest.raises(ValueError, match="normali"):
        load_manifest(p)


def test_shipping_manifest_is_collision_free_and_serves_both_spellings():
    """The four duplicate pairs are GONE (the guard above makes this
    permanent), and both spellings of a formerly-duplicated id resolve the
    surviving row exactly."""
    manifest = load_manifest()  # raises if any collision survived

    for query in ("claude-opus-4-8", "claude-opus-4.8"):
        match = match_manifest(manifest, query)
        assert match.exact, f"{query!r} no longer exact-matches after dedup"
        assert match.matched_key == "claude-opus-4-8"

    # A dotted-ONLY row, queried in the API's hyphenated form: reaches the
    # row EXACTLY rather than falling to the claude-sonnet-4 prefix row.
    match = match_manifest(manifest, "claude-sonnet-4-5")
    assert match.exact and match.matched_key == "claude-sonnet-4.5", (
        "the hyphenated query for a dotted-only row fell through to a "
        "prefix row -- the exact defect shape 79509feb patched by instance"
    )


# ===========================================================================
# resolve() -- profiles are spelling-invariant; prefix inheritance announces
# ===========================================================================

def _resolve(model_id: str):
    from server.engine_rebuild.capabilities import resolve

    return resolve(model_id, {}, relay_dir=NO_LIVE_CACHE)


def test_resolver_profiles_are_spelling_invariant():
    """The end-to-end property: both spellings of one model produce the same
    capability profile (id echo aside).  Uses a dotted-ONLY row, where the
    hyphenated query used to land on the claude-sonnet-4 prefix row instead."""
    dotted = _resolve("claude-sonnet-4.5")
    hyphen = _resolve("claude-sonnet-4-5")

    assert dotted.provenance == hyphen.provenance
    assert dotted.display_name == hyphen.display_name
    assert dotted.thinking_budget_control == hyphen.thinking_budget_control
    assert dotted.knowledge_cutoff == hyphen.knowledge_cutoff


def test_an_undeclared_model_at_the_floor_announces_itself(caplog):
    """THE 4-9 ANSWER, pinned.  An undeclared future model is ANNOUNCED, once
    per model per process, naming its nearest row.  Silence was the gap.

    modelsense-floor supersedes the VALUE twice over (C3-D1 kept the prefix
    row's value; opus55bridge D7 took the newest family member's): an id with
    no row of its own now runs at the safe floor -- the neighbour's row is a
    statement about a different model (the plan's "Astra review amendment").
    What C3-D1 pinned that still holds: the announcement fires once."""
    from server.engine_rebuild.capabilities.profile import Layer

    with caplog.at_level(logging.WARNING):
        profile = _resolve("claude-opus-4-9")

    assert profile.thinking_budget_control is False
    # reasonday-a: its thinking is the provider's route knob, never the row's
    assert profile.provenance["thinking_supported"] is Layer.ROUTE, "a neighbour's row leaked"
    assert Layer.ASSUMED not in profile.provenance.values(), "a neighbour's row leaked"
    assert profile.provenance.get("thinking_budget_control", Layer.FLOOR) is Layer.FLOOR

    inherit_warnings = [
        rec for rec in caplog.records
        if "claude-opus-4-8" in rec.getMessage() and "safe floor" in rec.getMessage()
    ]
    assert len(inherit_warnings) == 1, (
        "an undeclared claude-opus-4-9 runs at the floor and nothing says so"
    )

    with caplog.at_level(logging.WARNING):
        _resolve("claude-opus-4-9")
    inherit_warnings_after = [
        rec for rec in caplog.records
        if "claude-opus-4-8" in rec.getMessage() and "safe floor" in rec.getMessage()
    ]
    assert len(inherit_warnings_after) == 1, (
        "the announcement fires per resolve() call; resolution is hot and "
        "this would be the warning-fatigue failure again"
    )


def test_the_inheritance_latch_is_bounded():
    """CQ finding (2026-07-28).  ``cap_model_id`` is USER-REACHABLE -- the
    add-flow's manual-entry branch accepts an arbitrary typed model id and
    ``agent_manager`` resolves whatever the record holds -- so an unbounded
    latch grows one entry per distinct string, forever.  A slow leak that
    only shows up in a long-lived relay process is exactly the class no
    test catches unless one is written for it.

    Bounded FIFO at the house cap (``_ANCHOR_STATE``'s 512), which is why
    the store is a dict rather than a set: dicts preserve insertion order,
    so eviction is oldest-first instead of arbitrary."""
    from server.engine_rebuild.capabilities import resolver

    for i in range(resolver._PREFIX_INHERIT_WARNED_MAX + 50):
        _resolve(f"claude-opus-4-{i}-unprofiled")

    assert len(resolver._PREFIX_INHERIT_WARNED) <= resolver._PREFIX_INHERIT_WARNED_MAX, (
        f"the prefix-inheritance latch grew to "
        f"{len(resolver._PREFIX_INHERIT_WARNED)} entries, past its "
        f"{resolver._PREFIX_INHERIT_WARNED_MAX} cap -- a user-reachable "
        f"unbounded store in a long-lived process"
    )
    assert len(resolver._PREFIX_INHERIT_WARNED) > 0, (
        "the latch is empty; these ids should have taken the "
        "prefix-inheritance path and the cap assertion above is vacuous"
    )


def test_exactly_declared_models_do_not_announce(caplog):
    """The negative half: a model with an exact row resolves silently.  An
    announcement that fires during healthy operation trains readers to
    ignore it (the P-2 rider, once more)."""
    with caplog.at_level(logging.WARNING):
        _resolve("claude-opus-5")

    assert not [
        rec for rec in caplog.records if "safe floor" in rec.getMessage()
    ], "an exactly-declared model triggered the safe-floor announcement"
