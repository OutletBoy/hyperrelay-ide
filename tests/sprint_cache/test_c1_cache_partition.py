"""C1 -- cache partition: churn-class ordering, breakpoint metadata, per-model gate.

Oracle (ADR-022 -- the code is NEVER its own oracle):
  * docs/superpowers/specs/2026-07-24-prompt-cache-partition-design.md REV 3
    -- Sec 2.1 churn classes, Sec 2.2 precedence rider, Sec 2.3 allocation table
       + the <=4 invariant, Sec 2.5 per-model floors, Sec 6 acceptance.
  * docs/superpowers/audits/2026-07-25-anthropic-caching-audit.md
    -- SecA-3 the per-model token floors (Opus 5 / Fable 5 = 512, Sonnet 5 = 1024),
       SecA-2 "up to and including the block designated with cache_control".

Breakpoint semantics pinned here: an entry in ``cache_breakpoints`` is an index
INTO ``segments``; the marker attaches to ``segments[i]`` and the cached prefix
is ``segments[0..i]`` INCLUSIVE.  That is the Anthropic wire contract C2 maps
onto, so it is pinned at the metadata layer rather than discovered downstream.
"""
from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from server.engine_rebuild.assembler import PromptCompilationConfig, assemble
from server.engine_rebuild.dynamic_registry import get_default_registry

# The retired sentinel's literal value.  Pinned as a LITERAL, not imported --
# the constant is deleted by this slice, and a test that imports a deleted name
# cannot prove the string is absent from the wire.
_RETIRED_SENTINEL = "__SYSTEM_PROMPT_DYNAMIC_BOUNDARY__"


def _cfg(**overrides) -> PromptCompilationConfig:
    defaults = dict(
        agent_name="t",
        agent_id="t-01",
        provider="anthropic",
        model="claude-opus-5",
        project_root="/tmp/c1_proj",
        relay_dir="/tmp/c1_relay",
        enabled_tools=("file_read", "bash", "web_search"),
        session_context={"is_interactive": True, "skills_available": True},
    )
    defaults.update(overrides)
    return PromptCompilationConfig(**defaults)


def _names(payload) -> list[str]:
    """Segment-aligned section names, read off diagnostics."""
    return [fp.section_name for fp in payload.diagnostics.section_fingerprints]


# The C1 Task 1 churn classification, pinned HERE as the oracle.
#
# ADR-022: the code is never its own oracle.  Deriving the expectation from
# ``get_default_registry()`` would make the class guard agree with any flag
# edit by construction -- flip `mcp_servers` to cacheable=True and both the
# assembly AND the assertion move together, so the guard stays green while a
# churning section sits in the cached prefix.  That is precisely mutation proof
# (e).  So the classification is restated independently, from the measured
# audit, and the registry is checked AGAINST it.
#
# True  = session-static (safe inside the cached prefix)
# False = per-turn       (must never be inside it)
_EXPECTED_CHURN_CLASS: dict[str, bool] = {
    "agent_identity": True,
    "agent_role": True,
    "available_roles": True,
    "user_rules": True,
    # aimakeup-a: the make-up's sections change only when the person (or, from
    # part c, the AI) saves a layer -- the same class as user_rules and memory.
    "custom_instructions": True,
    "makeup_frame": True,
    "makeup_personality": True,
    "makeup_soul": True,
    "makeup_dreams": True,
    "relay_protocol": True,
    "output_style": True,
    "environment_info": False,      # C1 flag change: mid-session mutable state
    "language_preference": True,
    "skills": True,
    "self_improvement": True,       # skills-product-a: changes only with the tool list
    "saved_notes": True,            # skills-product-a: changes only when the user saves a note
    "session_context": True,        # C1 flag change: measured literal constant
    "tool_result_reminder": True,   # C1 flag change: measured literal constant
    "scratchpad": True,
    "mcp_servers": False,
    "memory": True,
    "token_budget": False,
}

# Non-registry sections the assembler emits itself.  The date/time block is the
# one genuinely minute-resolution block in the whole prompt, so the guard must
# cover it -- it is not in the registry and would otherwise be invisible to a
# registry-keyed check.
_NON_REGISTRY_PER_TURN: frozenset[str] = frozenset({"date_orientation"})


def _is_per_turn(name: str) -> bool:
    return _EXPECTED_CHURN_CLASS.get(name) is False or name in _NON_REGISTRY_PER_TURN


def _fake_section(name: str, text: str):
    """A (name, content) pair as ``evaluate_registry`` returns them."""
    return (name, text)


# ---------------------------------------------------------------------------
# 1 -- PromptPayload contract
# ---------------------------------------------------------------------------

def test_payload_exposes_cache_breakpoints_and_not_boundary_index():
    payload = assemble(_cfg())
    assert isinstance(payload.cache_breakpoints, tuple), (
        "cache_breakpoints must be a tuple of segment indices"
    )
    assert all(isinstance(i, int) for i in payload.cache_breakpoints)
    assert not hasattr(payload, "boundary_index"), (
        "boundary_index retires in C1 -- a surviving field lets consumers keep "
        "reading the single-boundary contract this slice replaces"
    )


def test_breakpoints_are_sorted_unique_and_in_range():
    payload = assemble(_cfg())
    bps = payload.cache_breakpoints
    assert list(bps) == sorted(set(bps)), "breakpoints must be sorted and unique"
    for i in bps:
        assert 0 <= i < len(payload.segments), f"breakpoint {i} out of range"


def test_diagnostics_fingerprints_align_one_to_one_with_segments():
    """The segment<->fingerprint 1:1 alignment is what makes every ordering
    assertion below readable by section NAME instead of by fragile prose."""
    payload = assemble(_cfg())
    assert len(payload.diagnostics.section_fingerprints) == len(payload.segments)


def test_retired_sentinel_never_appears_in_segments():
    payload = assemble(_cfg())
    for seg in payload.segments:
        assert _RETIRED_SENTINEL not in seg, (
            "the cache-partition sentinel is retired -- no marker string may "
            "survive in segments"
        )


def test_catalog_no_longer_exports_the_sentinel():
    from server.engine_rebuild import catalog
    assert not hasattr(catalog, "CACHE_PARTITION_BOUNDARY"), (
        "CACHE_PARTITION_BOUNDARY retires with the sentinel it named"
    )


# ---------------------------------------------------------------------------
# 2 -- churn-class ordering (Task 3)
# ---------------------------------------------------------------------------

def test_cacheable_registry_sections_all_precede_uncacheable_ones():
    """Deterministic: a synthetic registry INTERLEAVES the two classes, so the
    assertion is only satisfiable by an actual reorder.  Asserting against the
    real registry on a bare temp project_root is vacuous -- the heavy sections
    return None there and the two classes never both populate."""
    payload = _patched_assemble_with_registry(
        _cfg(),
        sections=[
            ("alpha_cacheable", True, "A" * 4000),
            ("beta_per_turn", False, "B" * 40),
            ("gamma_cacheable", True, "C" * 4000),
            ("delta_per_turn", False, "D" * 40),
        ],
    )
    names = _names(payload)
    emitted = {"alpha_cacheable": True, "beta_per_turn": False,
               "gamma_cacheable": True, "delta_per_turn": False}
    cacheable_pos = [i for i, n in enumerate(names) if emitted.get(n) is True]
    uncacheable_pos = [i for i, n in enumerate(names) if emitted.get(n) is False]
    assert cacheable_pos and uncacheable_pos, "fixture must populate both classes"
    assert max(cacheable_pos) < min(uncacheable_pos), (
        f"a cacheable=False section sits inside the cached region: "
        f"cacheable max={max(cacheable_pos)} uncacheable min={min(uncacheable_pos)} "
        f"names={names}"
    )


def test_class_guard_is_a_real_discriminator_on_a_degraded_arrangement():
    """Spec Sec 6(e) -- SELF-MUTATING (universal-test-discipline Sec 11).

    The guard predicate is applied to an arrangement that is degraded BY
    CONSTRUCTION (a per-turn section placed inside the cached prefix), so its
    discrimination is visible by reading rather than assumed.  The live guard --
    ``test_no_per_turn_section_sits_at_or_before_any_breakpoint`` -- runs the
    same predicate against the REAL assembly; mutation proof (e) reddens it
    externally.  Without this pair, a guard that never sees a bad arrangement
    proves only that the good one exists.
    """
    names = ["prefix", "stable", "per_turn_block", "tail"]
    classes = {"stable": True, "per_turn_block": False, "tail": True}
    degraded_last_bp = 3  # a breakpoint AFTER the per-turn block: the defect

    offenders = [
        (i, n) for i, n in enumerate(names[: degraded_last_bp + 1])
        if classes.get(n) is False
    ]
    assert offenders == [(2, "per_turn_block")], (
        "the guard predicate failed to flag a per-turn section inside the "
        "cached prefix -- it does not discriminate and the live guard is "
        "therefore worthless"
    )


def test_date_block_is_the_final_segment():
    payload = assemble(_cfg())
    assert _names(payload)[-1] == "date_orientation", (
        "the per-turn date/time block must be the LAST segment -- it is the one "
        "genuinely minute-resolution block and anything after it would be "
        "unreachable by the cache"
    )


def test_registry_flags_match_the_measured_churn_classification():
    """Flag-drift tripwire.  The registry's ``cacheable`` flags were dead
    metadata until C1 -- nothing had ever forced them to be true -- so they are
    checked against the measured classification rather than trusted.

    This is the assertion mutation proof (e) reddens: flipping any flag moves
    the registry away from the audited oracle, and a churning section admitted
    to the cached prefix is caught HERE, at the declaration, before it can
    reach the wire as a silent zero-hit cache in C2.
    """
    actual = {d.name: d.cacheable for d in get_default_registry()}
    assert actual == _EXPECTED_CHURN_CLASS, (
        "registry churn flags drifted from the C1 Task 1 measured "
        "classification; a flag change must be re-measured and this oracle "
        "updated deliberately, never silently"
    )


def test_no_per_turn_section_sits_at_or_before_any_breakpoint():
    """Spec Sec 6(e) CLASS GUARD -- the structural guard for the whole F1 class.

    Not "the date block is not at index 11", which pins one instance.  This
    fails ANY future edit that lets a churning section drift into a cached
    prefix, which is the defect class the spec diagnoses.  The per-turn set
    comes from the pinned oracle above, NOT from the registry.
    """
    # The session_context bag deliberately populates the per-turn sections that
    # would otherwise return None: a guard that cannot SEE a churning section
    # cannot catch one.  (Found by mutation proof (e): with a bare config,
    # mcp_servers never rendered, so flipping its flag left this assertion
    # green while the flag tripwire alone did the work.)
    payload = assemble(_cfg(
        project_root=".",
        relay_dir="relay",
        session_context={
            "is_interactive": True,
            "skills_available": True,
            "scratchpad_dir": "/tmp/c1_scratch",
            "mcp_server_names": ["playwright"],
            "mcp_tool_names": ["browser_navigate"],
        },
    ))
    if not payload.cache_breakpoints:
        pytest.skip("no breakpoint emitted on this config")
    names = _names(payload)
    rendered = set(names)
    for required in ("mcp_servers", "environment_info", "date_orientation"):
        assert required in rendered, (
            f"fixture must render the per-turn section {required!r}, else this "
            f"guard is vacuous for it"
        )
    last_bp = max(payload.cache_breakpoints)
    offenders = [
        (i, n) for i, n in enumerate(names[: last_bp + 1]) if _is_per_turn(n)
    ]
    assert offenders == [], (
        f"per-turn section(s) {offenders} sit inside the cached prefix closed "
        f"by breakpoint {last_bp} -- every turn would miss the ENTIRE prefix"
    )


# ---------------------------------------------------------------------------
# 3 -- Sec 2.2 precedence assertion (BINDING -- the slice's key risk)
# ---------------------------------------------------------------------------

def test_instruction_bearing_sections_keep_their_precedence_order():
    """Spec Sec 2.2: static rules -> skills -> memory -> agent_role (the
    provider_dialect step left with prompttruth).  User-authored content lands
    AFTER product content; a future reorder must not silently invert
    user-overrides-product."""
    payload = assemble(_cfg(project_root=".", relay_dir="relay"))
    names = _names(payload)
    anchors = ["static_system_rules", "skills", "memory", "agent_role"]
    positions = {a: names.index(a) for a in anchors if a in names}
    present = [a for a in anchors if a in positions]
    ordered = sorted(present, key=lambda a: positions[a])
    assert ordered == present, (
        f"precedence inverted: expected {present}, emitted order {ordered} "
        f"(positions={positions})"
    )


# ---------------------------------------------------------------------------
# 4 -- the generalized per-model gate (Task 4)
# ---------------------------------------------------------------------------

def test_cache_floor_is_per_model_not_a_constant():
    """Audit SecA-3: the historical flat 1024 is WRONG for two roster models."""
    from server.engine_rebuild.assembler import resolve_cache_min_tokens
    assert resolve_cache_min_tokens("claude-opus-5") == 512
    assert resolve_cache_min_tokens("claude-fable-5") == 512
    assert resolve_cache_min_tokens("claude-sonnet-5") == 1024


def test_unknown_model_gets_the_conservative_floor():
    from server.engine_rebuild.assembler import resolve_cache_min_tokens
    assert resolve_cache_min_tokens("some-model-nobody-knows") == 1024


def test_margin_is_derived_and_non_zero():
    from server.engine_rebuild.assembler import cache_breakpoint_margin
    assert cache_breakpoint_margin(512) > 0
    assert cache_breakpoint_margin(1024) > cache_breakpoint_margin(512), (
        "the margin scales with the floor -- it models a RELATIVE estimator "
        "error, not a fixed token count"
    )


def test_estimator_inflates_over_the_raw_cl100k_count():
    """Our offline encoder is cl100k (previous generation) with no Claude
    adjustment, so a raw count UNDER-states every roster model and the gate
    would withhold breakpoints that clear the floor.

    REWRITTEN 2026-07-27 ON MEASURED DATA.  The original asserted
    ``opus > sonnet`` from the C0 audit SecB-3 reading that only "4.7 and
    later" models carry the newer tokenizer.  Measurement against the
    AUTHORITATIVE counter contradicts that: one fixed corpus returned
    646/647/647/647 tokens for opus-5 / sonnet-5 / fable-5 / opus-4-8, and
    both calibration corpora returned identical counts across models -- they
    share a tokenizer at this endpoint.  Pinning opus > sonnet would now pin
    a measured falsehood, so the assertion moves to the property that IS
    true and IS load-bearing: the estimate must exceed the raw cl100k count
    for a measured model, because that under-count is what the factor
    exists to correct."""
    from server.engine_rebuild.assembler import estimate_prompt_tokens
    from server.engine_rebuild.token_counter import count_text

    text = "The quick brown fox jumps over the lazy dog. " * 200
    raw = count_text(text, "claude-opus-5")
    for model in ("claude-opus-5", "claude-sonnet-5", "claude-fable-5"):
        assert estimate_prompt_tokens(text, model) > raw, (
            f"{model} estimated at or below the raw cl100k count -- the "
            f"measured under-count (~1.64x on the real prefix) is uncorrected "
            f"and the gate will withhold breakpoints that clear the floor"
        )

    assert estimate_prompt_tokens(text, "some-unmeasured-model") == raw, (
        "an unmeasured model must fall to 1.0 and forfeit rather than guess: "
        "over-estimating emits a sub-floor marker that is SILENTLY ignored"
    )


def test_small_static_block_emits_no_breakpoint():
    """The gating intent inherited from test_b5: a prompt too small to reach the
    provider's minimum cacheable size gets no marker at all."""
    payload = _patched_assemble(_cfg(), force_static_text="x" * 50)
    assert payload.cache_breakpoints == (), (
        f"expected no breakpoint below the floor, got {payload.cache_breakpoints}"
    )


def test_large_static_block_emits_a_breakpoint_closing_the_product_static_class():
    """BP1 marks the LAST product-static block, because the prefix a marker
    closes is segments[0..i] INCLUSIVE.  Derived from the emitted labels rather
    than naming a block: which static block happens to render last is a detail
    of the producer table, not the contract under test."""
    from server.engine_rebuild.assembler import _STATIC_PRODUCERS

    payload = _patched_assemble(_cfg(), force_static_text="y" * 40_000)
    assert payload.cache_breakpoints, "expected a breakpoint above the floor"
    names = _names(payload)
    static_labels = {label for label, _ in _STATIC_PRODUCERS}

    first = payload.cache_breakpoints[0]
    assert names[first] in static_labels, (
        f"BP1 must attach to a product-static block; attached to {names[first]!r}"
    )
    assert names[first + 1] not in static_labels, (
        f"BP1 must attach to the LAST product-static block, but "
        f"{names[first + 1]!r} at index {first + 1} is still one"
    )


# ---------------------------------------------------------------------------
# 5 -- the <=4 structural invariant (Sec 2.3, enforced AT BUILD TIME)
# ---------------------------------------------------------------------------

def test_budget_invariant_rejects_a_fifth_breakpoint():
    from server.engine_rebuild.assembler import (
        MAX_CACHE_BREAKPOINTS,
        enforce_breakpoint_budget,
    )
    assert MAX_CACHE_BREAKPOINTS == 4
    enforce_breakpoint_budget((0, 1, 2, 3))          # at the cap: fine
    with pytest.raises(ValueError):
        enforce_breakpoint_budget((0, 1, 2, 3, 4))   # a 5th is a BUILD error


def test_assemble_never_exceeds_the_budget():
    from server.engine_rebuild.assembler import MAX_CACHE_BREAKPOINTS
    payload = assemble(_cfg())
    assert len(payload.cache_breakpoints) <= MAX_CACHE_BREAKPOINTS


# ---------------------------------------------------------------------------
# Shared: a mocked assemble that controls the static char count precisely
# ---------------------------------------------------------------------------

def _patched_assemble_with_registry(config, *, sections):
    """assemble() driven by a SYNTHETIC registry.

    ``sections`` is a list of ``(name, cacheable, content)``.  The registry is
    handed to the assembler INTERLEAVED (cacheable and per-turn alternating) so
    that any ordering assertion downstream is only satisfiable by a real
    reorder, never by the input order happening to be sorted already.
    """
    from server.engine_rebuild.assembler import assemble as _assemble
    from server.engine_rebuild.dynamic_registry import SectionDescriptor

    registry = [
        SectionDescriptor(name=n, display_label=n,
                          builder=lambda _ctx, _c=c: _c, cacheable=cacheable)
        for n, cacheable, c in sections
    ]
    pairs = [(n, c) for n, _cacheable, c in sections]

    with (
        patch("server.engine_rebuild.assembler.get_identity_prefix",
              return_value="PREFIX:"),
        patch("server.engine_rebuild.assembler.detect_session_kind",
              return_value=MagicMock()),
        patch("server.engine_rebuild.assembler.gather_environment",
              side_effect=RuntimeError("no filesystem in test")),
        patch("server.engine_rebuild.assembler.build_context_from_config",
              return_value=MagicMock()),
        patch("server.engine_rebuild.assembler.get_default_registry",
              return_value=registry),
        patch("server.engine_rebuild.assembler.evaluate_registry",
              return_value=pairs),
    ):
        return _assemble(config)


def _patched_assemble(config, *, force_static_text: str):
    from server.engine_rebuild.assembler import assemble as _assemble
    with (
        patch("server.engine_rebuild.assembler.get_identity_prefix",
              return_value="PREFIX:"),
        patch("server.engine_rebuild.assembler.detect_session_kind",
              return_value=MagicMock()),
        patch("server.engine_rebuild.assembler.produce_intro_block",
              return_value=force_static_text),
        patch("server.engine_rebuild.assembler.produce_system_rules_block",
              return_value=""),
        patch("server.engine_rebuild.assembler.produce_task_guidance_block",
              return_value=""),
        patch("server.engine_rebuild.assembler.produce_action_safety_block",
              return_value=""),
        patch("server.engine_rebuild.assembler.produce_tool_priority_block",
              return_value=""),
        patch("server.engine_rebuild.assembler.produce_web_search_hygiene_block",
              return_value=""),
        patch("server.engine_rebuild.assembler.produce_communication_style_block",
              return_value=""),
        patch("server.engine_rebuild.assembler.produce_response_efficiency_block",
              return_value=""),
        patch("server.engine_rebuild.assembler.produce_session_guidance_block",
              return_value=""),
        patch("server.engine_rebuild.assembler.gather_environment",
              side_effect=RuntimeError("no filesystem in test")),
        patch("server.engine_rebuild.assembler.evaluate_registry",
              return_value=[]),
        patch("server.engine_rebuild.assembler.get_default_registry",
              return_value=[]),
        patch("server.engine_rebuild.assembler.build_context_from_config",
              return_value=MagicMock()),
    ):
        return _assemble(config)


# ---------------------------------------------------------------------------
# CQ findings landed at C1-R adjudication (2026-07-27, both LOW)
# ---------------------------------------------------------------------------

def test_unprofiled_model_floor_warning_fires_on_cache_policy_logger():
    """CQ finding 1: the 'no documented cache floor' warning moved to
    cache_policy._log in the C1-R extraction, and NO test had ever asserted
    this specific warning -- the SB-3.49 sweep's apparent coverage was a
    coincidental double-count against an unrelated assembler._log assertion.
    This is the dedicated pin: an unprofiled model must warn (the floor is an
    assumption whose failure mode is silently-ignored markers), and a
    documented roster model must NOT (a warning that fires during healthy
    operation is one you train yourself to ignore -- the settle-budget
    lesson)."""
    from unittest.mock import patch as _patch
    from server.engine_rebuild import cache_policy as cp

    with _patch.object(cp, "_log") as log:
        value = cp.resolve_cache_min_tokens("totally-unknown-model-xyz")
    assert value == 1024, f"unprofiled model must fall to the FLOOR 1024, got {value}"
    assert log.warning.called, (
        "an unprofiled model resolved a cache floor without warning -- the "
        "assumption must be said out loud (silently-ignored markers are the "
        "failure mode)"
    )

    with _patch.object(cp, "_log") as log:
        value = cp.resolve_cache_min_tokens("claude-opus-5")
    assert value == 512, f"documented model must resolve its manifest floor, got {value}"
    assert not log.warning.called, (
        "a DOCUMENTED roster model warned on floor resolution -- a warning "
        "that fires during healthy operation trains readers to ignore it"
    )


def test_dynamic_registry_line_count_tripwire():
    """CQ finding 2: dynamic_registry.py crossed the sec-9 ~700 soft limit in
    C1 and NOBODY NOTICED until C1-R's review of an unrelated slice -- the
    deferral note's trigger relied on a future author reading a docstring.
    This is the mechanical guard: the sec-9 HARD ceiling (~1000) fails a test
    instead of waiting to be noticed. The agreed split line when it fires:
    builders move out, the descriptor table stays (see the file's TODO:
    EXTRACT note)."""
    import pathlib
    src = pathlib.Path(__file__).resolve().parents[2] / "server" / "engine_rebuild" / "dynamic_registry.py"
    count = len(src.read_text(encoding="utf-8").splitlines())
    assert count < 1000, (
        f"dynamic_registry.py is {count} lines -- past the sec-9 hard ceiling. "
        f"Execute the TODO: EXTRACT split (builders out, descriptors stay) "
        f"BEFORE adding more logic; do not raise this limit."
    )
