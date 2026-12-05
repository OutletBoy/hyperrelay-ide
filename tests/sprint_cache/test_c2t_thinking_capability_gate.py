"""C2-T -- the thinking-capability gate at the Anthropic wire.

ORACLE (ADR-022 -- current code is NEVER its own oracle).  Every value asserted
below is read from CURRENT OFFICIAL ANTHROPIC DOCUMENTATION retrieved
2026-07-28, not from the implementation:

  * ``platform.claude.com/docs/en/build-with-claude/thinking-troubleshooting``
    -- "Configurations each model rejects".  The authoritative per-model table:

        | Model             | Thinking types                   | Rejected 400 |
        | Claude Fable 5    | Adaptive only                    | "enabled"    |
        | Claude Opus 5     | Adaptive only                    | "enabled"    |
        | Claude Sonnet 5   | Adaptive only                    | "enabled"    |
        | Claude Opus 4.8   | Adaptive only                    | "enabled"    |
        | Claude Opus 4.7   | Adaptive only                    | "enabled"    |
        | Claude Opus 4.6   | Adaptive, extended (deprecated)  | None         |
        | Claude Sonnet 4.6 | Adaptive, extended (deprecated)  | None         |
        | Claude Opus 4.5   | Extended only                    | "adaptive"   |
        | Claude Sonnet 4.5 | Extended only                    | "adaptive"   |
        | Claude Haiku 4.5  | Extended only                    | "adaptive"   |

    and the verbatim 400 this slice exists to stop:
        '"thinking.type.enabled" is not supported for this model. Use
         "thinking.type.adaptive" and "output_config.effort" to control
         thinking behavior.'

  * ``platform.claude.com/docs/en/build-with-claude/extended-thinking``
    -- "Budget rules and tuning", verbatim: "**Minimum of 1,024 tokens.** The
    API rejects smaller values." and "**Less than `max_tokens`.**"
    -- "Migrating to adaptive thinking", verbatim: "remove `budget_tokens`, set
    `thinking: {type: \"adaptive\"}`, and control reasoning depth with
    `output_config: {effort: ...}` instead of a token budget."

  * CLAUDE.md Sec 14 (multi-provider parity) -- an honest capability gap always
    beats a fabricated capability, and a substitution the operator did not ask
    for must be announced, never silent.

WHY ``claude-opus-4.5`` IS THE BUDGET-CONTROL-TRUE FIXTURE.  The dispatch named
``claude-opus-4-8``.  The table above says Opus 4.8 is "Adaptive only" and
REJECTS ``"enabled"`` -- so pinning it as budget-control-TRUE would enshrine a
value the provider 400s on.  Opus 4.5 is listed "Extended only", which is
unambiguously budget-control-TRUE with no deprecation caveat.  The manifest's
``claude-opus-4-8: thinking_budget_control: true`` is reported as a defect
rather than pinned here; see the slice handback.
"""
from __future__ import annotations

import json
import logging
import pathlib

import pytest

from server.engine_rebuild.model_router import ModelConfig, Provider, get_model_config
from server.engine_rebuild.thinking_config import ThinkingMode, ThinkingSpec
from server.engine_rebuild.turn_handler import TurnContext
from server.engine_rebuild.workload import WorkloadKind

# ---------------------------------------------------------------------------
# Documented constants -- transcribed from the docs cited above, NOT imported
# from the implementation.  A test that reads its expected value out of the code
# it is testing cannot fail when the code is wrong (ADR-022).
# ---------------------------------------------------------------------------

DOCUMENTED_MIN_BUDGET_TOKENS = 1024
BUDGET_CONTROL_FALSE_MODEL = "claude-opus-5"     # table: "Adaptive only"
BUDGET_CONTROL_TRUE_MODEL = "claude-opus-4.5"    # table: "Extended only"

#: A relay dir that cannot exist, so ``resolve`` reads an EMPTY live layer.
#: Without this the assertions below would depend on whatever
#: ``relay/capability_cache.json`` happens to hold on the machine running them
#: -- that file is gitignored and machine-local, so a machine-dependent test
#: would pass here and fail in a clean checkout.
NO_LIVE_CACHE = "./__c2t_no_such_relay_dir__"


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture(autouse=True)
def _fresh_substitution_latch():
    """The substitution warning is latched once-per-model per process;
    without a reset, whichever test fires it first would swallow it for
    every later test in the same run and the pass/fail signal would depend
    on execution ORDER (the anchor-state fixture precedent)."""
    from server.engine_rebuild.anthropic_stream import (
        reset_thinking_substitution_warned,
    )

    reset_thinking_substitution_warned()
    yield
    reset_thinking_substitution_warned()


def _model(
    model_id: str = BUDGET_CONTROL_FALSE_MODEL,
    *,
    thinking_budget_control: bool,
    max_output_tokens: int = 8192,
) -> ModelConfig:
    """A ModelConfig with the capability axis set EXPLICITLY.

    The wire tests construct the axis rather than resolving it so the gate's
    logic is tested on its own, independent of manifest content.  The
    resolution tests below cover the manifest side separately.
    """
    return ModelConfig(
        model_id=model_id,
        provider=Provider.ANTHROPIC,
        max_output_tokens=max_output_tokens,
        supports_thinking=True,
        supports_vision=True,
        supports_effort=True,
        context_window=200_000,
        thinking_budget_control=thinking_budget_control,
    )


def _ctx(model: ModelConfig, spec: ThinkingSpec) -> TurnContext:
    return TurnContext(
        messages=({"role": "user", "content": "hello"},),
        system_blocks=("system",),
        enabled_tools=(),
        model_config=model,
        thinking_spec=spec,
        effort_level=None,
        workload_kind=WorkloadKind.INTERACTIVE,
        session_id="c2t-session",
        api_key="test-key",
        cache_breakpoints=(),
    )


def _build(context: TurnContext) -> dict:
    from server.engine_rebuild.anthropic_stream import _build_request_params

    return _build_request_params(context)


def _resolve(model_id: str, **overrides):
    """Resolve *model_id* against manifest+floor with NO live layer."""
    from server.engine_rebuild.capabilities import resolve

    record = {"provider": "anthropic", "model": model_id}
    if overrides:
        record["capability_overrides"] = dict(overrides)
    return resolve(model_id, record, relay_dir=NO_LIVE_CACHE)


# ===========================================================================
# TASK A -- the axis reaches the wire's view of the model
# ===========================================================================

def test_model_config_carries_thinking_budget_control_and_is_defaulted():
    """Task A.  The field must exist AND carry a default, matching the
    ``thinking_levels`` / ``temperature_max`` precedent -- a required field
    would break every legacy constructor in the tree at once.

    The default must be ``False``: a legacy constructor that omits the axis
    then routes through the gate (safe), where ``True`` would route it to the
    shape the flagship 400s on.  Defaulting to the broken path is the exact
    failure mode this slice exists to remove.
    """
    from dataclasses import fields

    names = {f.name for f in fields(ModelConfig)}
    assert "thinking_budget_control" in names, (
        "ModelConfig has no thinking_budget_control field -- the wire cannot "
        "ask whether this model accepts thinking.type=enabled"
    )

    legacy = ModelConfig(
        model_id="whatever",
        provider=Provider.ANTHROPIC,
        max_output_tokens=4096,
        supports_thinking=True,
        supports_vision=False,
        supports_effort=False,
        context_window=1000,
    )
    assert legacy.thinking_budget_control is False, (
        "the default must be False (route to the gate). A True default "
        "silently re-enables thinking.type=enabled for every constructor "
        "that predates this field."
    )


def test_get_model_config_populates_the_axis_from_the_profile():
    """Task A.  The view must actually carry the resolved value, not the
    dataclass default -- otherwise the gate reads a constant."""
    assert get_model_config(BUDGET_CONTROL_TRUE_MODEL).thinking_budget_control is True, (
        f"{BUDGET_CONTROL_TRUE_MODEL} is 'Extended only' per the documented "
        f"table; get_model_config must surface that as True"
    )
    assert get_model_config(BUDGET_CONTROL_FALSE_MODEL).thinking_budget_control is False, (
        f"{BUDGET_CONTROL_FALSE_MODEL} is 'Adaptive only' per the documented "
        f"table; get_model_config must surface that as False"
    )


# ===========================================================================
# TASK E1 -- the gate fires: ENABLED + no budget control -> adaptive, announced
# ===========================================================================

def test_enabled_spec_on_a_budget_control_false_model_does_not_emit_enabled(caplog):
    """E1.  The defect, stated as a test.

    ``thinking={"type":"enabled","budget_tokens":N}`` on a model the docs list
    as "Adaptive only" is the request that returns the verbatim 400 quoted in
    this module's docstring.  The bridge must not build it.
    """
    ctx = _ctx(
        _model(BUDGET_CONTROL_FALSE_MODEL, thinking_budget_control=False),
        ThinkingSpec(mode=ThinkingMode.ENABLED, budget_tokens=4000),
    )
    with caplog.at_level(logging.WARNING):
        params = _build(ctx)

    thinking = params.get("thinking")
    assert thinking is not None, "thinking was dropped entirely, not substituted"
    assert thinking.get("type") != "enabled", (
        "the bridge emitted thinking.type=enabled for a model that rejects it "
        "with a 400 -- this is the C2-T defect"
    )
    assert thinking == {"type": "adaptive"}, (
        "the documented substitute is thinking.type=adaptive (see the "
        "'Migrating to adaptive thinking' quote in this module's docstring)"
    )
    assert "budget_tokens" not in thinking, (
        "budget_tokens must be removed, not carried onto the adaptive shape"
    )

    assert any(
        BUDGET_CONTROL_FALSE_MODEL in rec.getMessage()
        and "adaptive" in rec.getMessage().lower()
        for rec in caplog.records
    ), (
        "the substitution was silent. An operator who asked for non-adaptive "
        "thinking must be told they did not get it -- a silent capability "
        "substitution is the CLAUDE.md Sec 14 anti-pattern"
    )


# ===========================================================================
# TASK E2 -- the gate does NOT over-fire
# ===========================================================================

def test_enabled_spec_on_a_budget_control_true_model_is_untouched():
    """E2.  A guard that fires during healthy operation is one you learn to
    ignore.  A model the docs list as "Extended only" genuinely has budget
    control and must keep it."""
    ctx = _ctx(
        _model(BUDGET_CONTROL_TRUE_MODEL, thinking_budget_control=True),
        ThinkingSpec(mode=ThinkingMode.ENABLED, budget_tokens=4000),
    )
    params = _build(ctx)

    assert params["thinking"]["type"] == "enabled", (
        f"the gate stripped extended thinking from {BUDGET_CONTROL_TRUE_MODEL}, "
        f"which the documented table lists as 'Extended only' -- and which "
        f"REJECTS thinking.type=adaptive with its own 400"
    )
    assert params["thinking"]["budget_tokens"] == 4000


def test_adaptive_spec_is_unchanged_by_the_gate():
    """E2 sibling.  The gate must only touch the ENABLED branch."""
    for control in (True, False):
        ctx = _ctx(
            _model(thinking_budget_control=control),
            ThinkingSpec(mode=ThinkingMode.ADAPTIVE, budget_tokens=None),
        )
        assert _build(ctx)["thinking"] == {"type": "adaptive"}


def test_disabled_spec_still_omits_the_thinking_key():
    """E2 sibling.  DISABLED must keep omitting the key on both sides of the
    gate -- the gate must not resurrect thinking for a turn that declined it."""
    for control in (True, False):
        ctx = _ctx(
            _model(thinking_budget_control=control),
            ThinkingSpec(mode=ThinkingMode.DISABLED, budget_tokens=None),
        )
        assert "thinking" not in _build(ctx)


def test_the_effort_path_cannot_smuggle_the_rejected_shape_past_the_gate(caplog):
    """E1 completeness counter-check -- there are TWO writers of
    ``params["thinking"]``, not one.

    ``effort_system._resolve_anthropic`` builds
    ``{"type": "enabled", "budget_tokens": N}`` from the effort tier, and
    ``_build_request_params`` only strips that when the spec is NOT DISABLED.
    So the DISABLED-spec-plus-effort-level combination -- an operator who set
    HYPERRELAY_DISABLE_THINKING=1 on a thinking-capable model while an effort
    level is configured -- reaches the wire through a branch the ENABLED gate
    never sees.  Gating one writer and declaring the shape unreachable is the
    single-writer mistake; both writers get the check.
    """
    from server.engine_rebuild.effort_system import EffortLevel

    model = _model(BUDGET_CONTROL_FALSE_MODEL, thinking_budget_control=False)
    ctx = TurnContext(
        messages=({"role": "user", "content": "hello"},),
        system_blocks=("system",),
        enabled_tools=(),
        model_config=model,
        thinking_spec=ThinkingSpec(mode=ThinkingMode.DISABLED, budget_tokens=None),
        effort_level=EffortLevel.HIGH,
        workload_kind=WorkloadKind.INTERACTIVE,
        session_id="c2t-effort",
        api_key="test-key",
        cache_breakpoints=(),
    )
    with caplog.at_level(logging.WARNING):
        params = _build(ctx)

    thinking = params.get("thinking")
    assert not (thinking and thinking.get("type") == "enabled"), (
        "the effort path wrote thinking.type=enabled for a model that rejects "
        "it -- the gate covers only the ThinkingSpec writer and this second "
        "writer walks around it"
    )


# ===========================================================================
# TASK E3 -- the budget floor
# ===========================================================================

def test_sub_minimum_budget_is_raised_to_the_documented_floor(caplog):
    """E3.  Defect 2, masked behind defect 1 and separately real.

    The clamp at the wire was an UPPER bound only, so a configured budget below
    the documented minimum passed straight through and 400d.
    """
    ctx = _ctx(
        _model(BUDGET_CONTROL_TRUE_MODEL, thinking_budget_control=True),
        ThinkingSpec(mode=ThinkingMode.ENABLED, budget_tokens=200),
    )
    with caplog.at_level(logging.WARNING):
        params = _build(ctx)

    assert params["thinking"]["budget_tokens"] == DOCUMENTED_MIN_BUDGET_TOKENS, (
        f"a configured budget of 200 was sent as-is; the API documents a "
        f"minimum of {DOCUMENTED_MIN_BUDGET_TOKENS} and rejects smaller values"
    )
    assert any("200" in rec.getMessage() for rec in caplog.records), (
        "raising the budget changes what the operator configured and must be "
        "announced"
    )


def test_upper_clamp_still_holds_after_the_floor_is_added():
    """E3 sibling.  The floor must not cost us the pre-existing upper clamp:
    the docs also require budget_tokens < max_tokens."""
    ctx = _ctx(
        _model(BUDGET_CONTROL_TRUE_MODEL, thinking_budget_control=True,
               max_output_tokens=4096),
        ThinkingSpec(mode=ThinkingMode.ENABLED, budget_tokens=999_999),
    )
    assert _build(ctx)["thinking"]["budget_tokens"] == 4095


def test_budget_at_the_documented_minimum_is_left_alone():
    """E3 sibling.  The floor raises what is BELOW it and nothing else."""
    ctx = _ctx(
        _model(BUDGET_CONTROL_TRUE_MODEL, thinking_budget_control=True),
        ThinkingSpec(mode=ThinkingMode.ENABLED,
                     budget_tokens=DOCUMENTED_MIN_BUDGET_TOKENS),
    )
    assert (_build(ctx)["thinking"]["budget_tokens"]
            == DOCUMENTED_MIN_BUDGET_TOKENS)


def test_unsatisfiable_budget_window_omits_thinking_rather_than_400ing(caplog):
    """E3 sibling.  When ``max_tokens`` is itself at or below the documented
    minimum, NO budget satisfies both documented rules at once (>= 1024 AND
    < max_tokens).  Emitting either bound would be knowingly building a
    request the API rejects, so the honest outcome is no thinking key plus a
    loud warning -- an honest capability gap, never a fabricated one."""
    ctx = _ctx(
        _model(BUDGET_CONTROL_TRUE_MODEL, thinking_budget_control=True,
               max_output_tokens=512),
        ThinkingSpec(mode=ThinkingMode.ENABLED, budget_tokens=4000),
    )
    with caplog.at_level(logging.WARNING):
        params = _build(ctx)

    assert "thinking" not in params, (
        "a budget window of max_tokens=512 admits no valid budget_tokens; "
        "the bridge must not send one it knows the API rejects"
    )
    assert any("512" in rec.getMessage() for rec in caplog.records)


# ===========================================================================
# TASK A2 -- the axis is DECLARED, and the property is asserted (not 3 values)
# ===========================================================================

def _manifest_entries() -> dict:
    path = (pathlib.Path(__file__).resolve().parents[2] / "server"
            / "engine_rebuild" / "capabilities" / "manifest_data.json")
    return json.loads(path.read_text(encoding="utf-8"))["entries"]


#: The one Anthropic manifest key that is a CATCH-ALL STEM rather than a model.
#: Excluded from the declaration property below and pinned separately, because
#: its job is to catch ids no entry names -- see the test that follows.
_CATCH_ALL_STEM = "claude-"


def test_every_thinking_capable_anthropic_entry_declares_budget_control():
    """A2 REQUIRED GUARD -- assert the PROPERTY, not the three values.

    Declaring the axis for today's three roster models fixes today and leaves
    the trap set for the fourth: the next model's entry gets written by someone
    copying a sibling, and EVERY Claude 4.x sibling says ``true``.  A test that
    pins three values is silent about a model it has never heard of.

    ENUMERATION SOURCE: the committed manifest itself, filtered to
    Anthropic-family entries that claim ``thinking_supported``.  Chosen because
    it is the only source that is (a) in the repo, so it works in a clean
    checkout, and (b) self-updating, so it grows the moment a new model is
    added -- which is exactly the moment the decision should be forced.

    WHAT THIS SOURCE CANNOT SEE (stated plainly rather than implied):
      * a model with NO manifest entry at all -- it prefix-matches the
        ``claude-`` catch-all instead, which the next test pins;
      * a model known only to the machine-local live cache -- that layer never
        writes this axis (measured: 0 of 192 entries), so such a model also
        lands on the catch-all;
      * non-Anthropic providers, which this Anthropic-only gate does not read.
    """
    undeclared = [
        key for key, entry in _manifest_entries().items()
        if key.lower().startswith("claude") and key != _CATCH_ALL_STEM
        and entry.get("axes", {}).get("thinking_supported") is True
        and _resolve(key).provenance.get("thinking_budget_control") is None
    ]
    assert not undeclared, (
        f"these thinking-capable Anthropic models resolve "
        f"thinking_budget_control by ABSENCE, not by declaration: "
        f"{sorted(undeclared)}. The value they land on is a dataclass default "
        f"nobody chose, and every neighbouring entry declares 'true' -- so the "
        f"next person to copy one silently re-enables the shape the flagship "
        f"rejects with a 400. Look the model up in the provider's own "
        f"per-model thinking table and declare the value."
    )


def test_the_catch_all_claude_stem_resolves_to_the_safe_value():
    """A2 sibling.  A Claude id no entry names falls through to the ``claude-``
    stem.  That stem does not declare this axis, so the value it lands on is an
    absence -- and it happens to be the SAFE absence (False routes through the
    gate to adaptive; True would route to the 400).

    This pins the safe outcome so a future edit to the stem cannot flip it
    unnoticed.  It does NOT make the stem's silence acceptable: declaring it
    explicitly is the hardening, and is reported as a follow-up.
    """
    profile = _resolve("claude-some-unreleased-model-9")
    assert profile.thinking_budget_control is False, (
        "an unprofiled Claude model must land on the SAFE side of the gate; "
        "resolving True here would send thinking.type=enabled to a model "
        "nothing knows anything about"
    )


def test_roster_models_are_declared_false_in_the_manifest():
    """A2.  The three roster models specifically, with provenance proving the
    value came from a declaration rather than from absence."""
    from server.engine_rebuild.capabilities.profile import Layer

    for model in ("claude-opus-5", "claude-sonnet-5", "claude-fable-5"):
        profile = _resolve(model)
        assert profile.thinking_budget_control is False, model
        assert profile.provenance.get("thinking_budget_control") is Layer.MANIFEST, (
            f"{model} resolves thinking_budget_control with provenance "
            f"{profile.provenance.get('thinking_budget_control')!r} -- the gate "
            f"must rest on a declaration, not on an accident"
        )


# ===========================================================================
# TASK E4 -- capability-drift tripwire
# ===========================================================================

def test_capability_drift_tripwire_on_the_axis_the_gate_depends_on():
    """E4.  The gate is only as correct as the axis values under it.  Pin them
    so the day a manifest edit flips one, the failure lands on the person
    holding the context rather than on a live 400 weeks later.

    Values are transcribed from the provider's per-model table (this module's
    docstring), NOT read back out of the manifest.

    NOTE ON ``claude-opus-4-8``: the dispatch prescribed pinning it True.  The
    provider's table lists Opus 4.8 as "Adaptive only", rejecting ``enabled``,
    so True is a value the docs contradict.  It is deliberately NOT pinned in
    either direction here and is reported as a manifest defect instead --
    pinning a doc-contradicting value is how a wrong value becomes permanent.
    """
    expected = {
        # documented "Adaptive only" -- rejects thinking.type=enabled
        "claude-opus-5": False,
        "claude-sonnet-5": False,
        "claude-fable-5": False,
        # documented "Extended only" -- rejects thinking.type=adaptive
        "claude-opus-4.5": True,
        "claude-sonnet-4.5": True,
        "claude-haiku-4-5": True,
        # documented "Adaptive, extended (deprecated)" -- accepts both
        "claude-sonnet-4.6": True,
    }
    actual = {m: _resolve(m).thinking_budget_control for m in expected}
    assert actual == expected, (
        f"capability drift: {actual} != {expected}. These values come from the "
        f"provider's published per-model thinking table (retrieved 2026-07-28). "
        f"If the provider changed, re-read the table and update BOTH the "
        f"manifest and this expectation together."
    )


# ===========================================================================
# TASK B2 -- which layers the gate resolves through
# ===========================================================================

def test_the_gate_is_not_overridable_by_a_user_declaration():
    """B2.  ``thinking_budget_control`` is a WIDENABLE axis, and WIDENABLE
    merges USER first.  A user declaration therefore BEATS the manifest, and a
    user declaring ``true`` would re-enable the exact shape that hard-400s --
    defeating this gate.

    The failure is asymmetric, which is what makes it decidable:
      * user says TRUE where reality is false -> hard 400; gate defeated.
      * user says FALSE where reality is true -> falls back to adaptive; works.

    So the gate resolves through LIVE -> MANIFEST -> FLOOR with the USER layer
    structurally excluded, matching ``resolve_cache_min_tokens``'s explicit
    ``user={}`` for the same axis class one slice earlier.  A safety gate must
    not be widenable by the layer with the least information.

    This test pins that property against the exposure, so a future change that
    threads overrides into the view reddens here instead of at a live 400.
    """
    # The exposure is real: resolve() honours the user layer.
    widened = _resolve("claude-opus-5", thinking_budget_control=True)
    assert widened.thinking_budget_control is True, (
        "premise check: a user declaration is expected to widen resolve(); if "
        "this fails the axis class changed and this test needs rewriting"
    )

    # The gate does not read that resolution.
    view = get_model_config("claude-opus-5")
    assert view.thinking_budget_control is False, (
        "get_model_config -- the ONLY constructor of the ModelConfig the wire "
        "reads -- must resolve this axis without a user layer. It builds a "
        "record carrying no capability_overrides and passes no chat_overrides; "
        "if that changes, a user declaration reaches a safety gate."
    )

    # ... and the wire built from it still refuses the rejected shape.
    ctx = _ctx(view, ThinkingSpec(mode=ThinkingMode.ENABLED, budget_tokens=4000))
    assert _build(ctx)["thinking"]["type"] != "enabled", (
        "the gate is decorative: a model resolved through the real view still "
        "reached the shape the provider rejects"
    )


# ===========================================================================
# TASK D -- the extraction and its tripwire
# ===========================================================================

def test_cache_marker_helpers_live_in_their_own_module():
    """D1.  The cache-marker block moved out of the stream normalizer."""
    from server.engine_rebuild import anthropic_cache_markers as markers

    for name in (
        "count_cache_markers",
        "reset_cache_anchor_state",
        "apply_cache_markers",
        "normalize_message_content",
    ):
        assert hasattr(markers, name), f"{name} missing from the extracted module"


def test_the_extraction_is_a_pure_move_for_existing_importers():
    """D1.  PURE MOVE: every symbol an out-of-territory importer already binds
    from ``anthropic_stream`` still resolves there, and is the SAME object as
    the one in the new module -- a re-export, not a copy.  A copy would let the
    two drift, and the anchor store is stateful, so two copies would mean two
    stores and a silently broken anchor."""
    from server.engine_rebuild import anthropic_cache_markers as markers
    from server.engine_rebuild import anthropic_stream as bridge

    assert bridge.reset_cache_anchor_state is markers.reset_cache_anchor_state
    assert bridge.count_cache_markers is markers.count_cache_markers


def test_anthropic_stream_line_count_tripwire():
    """D2.  ``anthropic_stream.py`` was at 766 lines -- already past the Sec 9
    ~700 soft limit -- and this slice ADDS to it.  ``dynamic_registry.py``
    drifted 695 -> 718 -> 737 and the first crossing went unnoticed until an
    unrelated review caught it; the answer there was a mechanical tripwire at
    the hard ceiling, and this is the same guard for this file.

    The agreed split when it fires next: the request-parameter assembly
    (``_build_request_params`` and the thinking/effort/header helpers under it)
    moves to its own module, leaving the event normalizer behind.
    """
    src = (pathlib.Path(__file__).resolve().parents[2] / "server"
           / "engine_rebuild" / "anthropic_stream.py")
    count = len(src.read_text(encoding="utf-8").splitlines())
    assert count < 1000, (
        f"anthropic_stream.py is {count} lines -- past the Sec 9 hard ceiling. "
        f"Execute the agreed split (request-parameter assembly out, event "
        f"normalizer stays) BEFORE adding more logic; do not raise this limit."
    )
    # HARD CEILING ONLY, on purpose (post-seal CQ finding 1, ruled 2026-07-28).
    # The Sec 9 soft limit is a plan-to-refactor signal, not a test failure:
    # a soft assert here would have failed on the very file it was written
    # for (anthropic_stream.py stood at 766 before the C2-T extraction), and
    # C1-R's dynamic_registry precedent is hard-ceiling-only for the same
    # reason.  Legitimate bounded additions to a ~700-line file must not
    # redden a suite; the ceiling is where drift becomes a defect.


def test_the_substitution_warning_fires_once_per_model_not_per_turn(caplog):
    """Post-seal CQ finding 3.  The gate runs on EVERY turn, so a session
    pinned to an affected model would log the identical substitution warning
    per turn until it reads as noise -- the warning-fatigue failure the P-2
    discriminator rider names, on a different surface.  Latched once per
    model per process (precedent: web_fetch's accessor-failure latch); a
    mid-session switch to a SECOND affected model is a new fact and earns
    its own single warning, which is why the latch keys on the warning's
    subject rather than the process."""
    from server.engine_rebuild.anthropic_stream import _resolve_thinking_param

    spec = ThinkingSpec(mode=ThinkingMode.ENABLED, budget_tokens=2048)
    model_a = _model(thinking_budget_control=False)

    with caplog.at_level(logging.WARNING):
        _resolve_thinking_param(spec, model_a, 8192)
        _resolve_thinking_param(spec, model_a, 8192)

    def _substitution_records():
        return [
            rec for rec in caplog.records if "substituting" in rec.getMessage()
        ]

    assert len(_substitution_records()) == 1, (
        "the substitution warning fired per turn; a session pinned to an "
        "affected model logs it until the operator learns to ignore it"
    )

    model_b = _model("claude-sonnet-5", thinking_budget_control=False)
    with caplog.at_level(logging.WARNING):
        _resolve_thinking_param(spec, model_b, 8192)

    assert len(_substitution_records()) == 2, (
        "the latch swallowed a DIFFERENT model's warning; the latch key is "
        "the warning's subject (the model), not the whole process"
    )
