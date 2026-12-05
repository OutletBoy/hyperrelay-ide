"""e2-s1 Task 3 -- sub-toggle x consult-gate semantics (design sec-5 R-3).

R-3 chose EXCLUSION over marker-filtering, and the choice is the load-bearing
behaviour of this whole slice.

A marker-FILTER implementation reads naturally: "drop the disabled markers, then run
the existing gate." Under STANDARD it behaves correctly. Under STRICT it makes every
sub-toggle a DEAD CONTROL -- STRICT consults every in-band promotion regardless of
markers, so the user switches a class off, the reviewer keeps consulting it, and
nothing in the UI says so. A control that silently does nothing is the
affordance-over-promise defect class this epic exists to prevent.

So the contract is: an action whose marker set is NON-EMPTY and lies ENTIRELY inside
the user's disabled classes is excluded from consult at BOTH sensitivities. STRICT's
review of everything else -- including marker-free routine actions -- is untouched.

The inversion that creates (a routine edit consults under STRICT while a disabled-class
repl does not) is the user's explicit, warned choice; the sub-off warning copy names it.

THREE THINGS THIS FILE PINS THAT NOTHING ELSE WOULD CATCH:

  * MIXED markers still consult. Excluding an action because ONE of its markers was
    switched off would let "turn off Commands" silently also turn off Deletes for any
    action that happens to do both -- the widest possible reading of a narrow switch.

  * FAILCLOSED is never excludable, EVEN when a config is constructed with it in the
    denylist. Persistence coercion already strips it, so this is defence in depth
    against a caller that builds an A3Config directly -- the gate must not be the one
    place that trusts its input.

  * The skip is recorded to AUDIT and stays out of the model's tool result (rail R3 /
    census E5). A model-readable "review skipped by your setting" note is a map of the
    dark lane; the user needs it, the model must never see it.
"""
from __future__ import annotations

import asyncio

import pytest

from server.engine_rebuild.confinement import a3_overseer
from server.engine_rebuild.confinement.a3_band import (
    MARKER_DELETE,
    MARKER_FAILCLOSED,
    MARKER_OPAQUE_SOURCE_BASH,
    MARKER_PATH_SWEEP,
    MARKER_SPAWN,
)
from server.engine_rebuild.confinement.a3_config import A3Config
from server.engine_rebuild.confinement.effects import Effect, EffectSet
from server.engine_rebuild.confinement.a3_overseer import (
    CONSULT_STATUS_DISABLED_CLASS_PREFIX,
    CONSULT_STATUS_MARKER_FREE,
    review,
)
from server.engine_rebuild.permission_engine import PermissionDecision, PermissionTier


ASK = PermissionTier.ASK_USER
SAFE = PermissionTier.SAFE_AUTO


def _d(tier, *, never_auto=False, reason="r"):
    return PermissionDecision(tier=tier, reason=reason, never_auto=never_auto)


def _delete_only() -> EffectSet:
    """A single-class action: one delete, one path -> exactly ``delete_effect``.

    Deliberately a FILE tool. There is no such thing as a spawn-only action: a shell
    EffectSet always also carries its A3-R7 opaque-source marker (verified at source
    -- ``consult_markers`` on a bash set returns BOTH ``spawn_argv`` and
    ``opaque_source_bash``), so a file delete is the honest single-marker shape."""
    return EffectSet("file_delete", (Effect("/ws/x", "DELETE", "param"),), (), (), False, ())


def _delete_and_sweep() -> EffectSet:
    """Five deletes in one action -> ``delete_effect`` AND ``path_sweep``: two
    classes, so a switch aimed at one of them must not carry the other."""
    return EffectSet(
        "file_delete",
        tuple(Effect(f"/ws/x{i}", "DELETE", "param") for i in range(5)),
        (), (), False, (),
    )


def _bash_action() -> EffectSet:
    """The real-world two-class shape: every bash action trips ``spawn_argv`` AND
    ``opaque_source_bash``. Kept as its own fixture because it is the case a user is
    most likely to meet -- switching off Commands alone does NOT quiet a shell
    action, and the sub-off warning copy has to say so."""
    return EffectSet("bash", (), (), ("touch", "/ws/x"), False, ())


def _routine() -> EffectSet:
    """A routine in-workspace write: no marker at all."""
    return EffectSet("file_write", (Effect("/ws/notes.txt", "WRITE", "param"),), (), (), False, ())


class _Unreadable:
    """An EffectSet shape the band table cannot read -- raises on attribute access,
    so consult_markers fails closed to MARKER_FAILCLOSED."""

    # realauto-a (649e9860a): auto mode cards an unnamed tool before the gate, so
    # this is a REAL tool whose effects cannot be read -- the shape the gate catches.
    tool_name = "bash"

    @property
    def effects(self):
        raise RuntimeError("unreadable effect set")


def _promotion():
    """The promotion band: a plain ASK_USER pre-decision promoted to SAFE_AUTO."""
    return _d(ASK), _d(SAFE)


def _run(effect_set, config, *, client_call=None):
    pre, final = _promotion()

    async def _never_called(reviewer, payload, *, session_id):
        raise AssertionError("the reviewer was consulted when it should not have been")

    return asyncio.run(review(
        effect_set, pre, final,
        session_id="s1",
        mode="auto",
        _config=config,
        _reviewer=object(),                       # a resolved reviewer, so nothing else skips
        _client_call=client_call or _never_called,
    ))


def _consulting_call(verdict_reason="ok"):
    from server.engine_rebuild.confinement.a3_client import A3Verdict

    async def _call(reviewer, payload, *, session_id):
        return A3Verdict("allow", verdict_reason, 0.9)

    return _call


# ---------------------------------------------------------------------------
# 1 -- STANDARD: the switch works, and only for what it names
# ---------------------------------------------------------------------------

def test_standard_class_off_in_class_action_is_not_consulted():
    result = _run(_delete_only(), A3Config(disabled_classes=(MARKER_DELETE,)))
    assert result.consulted is False
    assert result.a3_consult_status.startswith(CONSULT_STATUS_DISABLED_CLASS_PREFIX)
    assert MARKER_DELETE in result.a3_consult_status


def test_standard_class_on_in_class_action_is_consulted():
    """The control-pair: same action, empty denylist -> the reviewer IS consulted.
    Without this the skip test would pass even if the gate skipped everything."""
    result = _run(_delete_only(), A3Config(), client_call=_consulting_call())
    assert result.consulted is True


def test_mixed_markers_still_consult():
    """One disabled class does not carry the other. Five deletes trip Deletes AND
    Bulk sweeps; with only Deletes switched off the action still reaches the
    reviewer -- the user switched off one class, not every action that touches it."""
    result = _run(
        _delete_and_sweep(),
        A3Config(disabled_classes=(MARKER_DELETE,)),
        client_call=_consulting_call(),
    )
    assert result.consulted is True


def test_both_markers_off_excludes_the_action():
    """The other side of the same boundary: when EVERY class the action trips is off,
    the exclusion applies, and the status names both."""
    result = _run(
        _delete_and_sweep(),
        A3Config(disabled_classes=(MARKER_DELETE, MARKER_PATH_SWEEP)),
    )
    assert result.consulted is False
    assert MARKER_DELETE in result.a3_consult_status
    assert MARKER_PATH_SWEEP in result.a3_consult_status


def test_a_shell_action_needs_both_of_its_classes_off(monkeypatch):
    """The case a real user meets first, pinned so the UI copy cannot drift from it.

    A bash action belongs to TWO classes -- Commands and Unanalyzed code (Bash) --
    because A3-R7 registered opaque-source sight as its own review dimension. Under
    the entirely-within rule, switching off Commands alone therefore does NOT quiet
    a shell action. That is the SAFE direction (narrower exclusion), but it is not
    what a user reading one toggle would assume, so the sub-off warning modal states
    that an action can belong to several classes and review stops only when all of
    them are off."""
    only_commands = _run(
        _bash_action(),
        A3Config(disabled_classes=(MARKER_SPAWN,)),
        client_call=_consulting_call(),
    )
    assert only_commands.consulted is True

    both = _run(
        _bash_action(),
        A3Config(disabled_classes=(MARKER_SPAWN, MARKER_OPAQUE_SOURCE_BASH)),
    )
    assert both.consulted is False


def test_standard_marker_free_action_keeps_its_own_skip_status():
    """The pre-existing token-economy skip is untouched and stays DISTINGUISHABLE
    from a user-setting skip -- the audit must be able to tell "nothing risky here"
    from "the user switched this class off"."""
    result = _run(_routine(), A3Config())
    assert result.consulted is False
    assert result.a3_consult_status == CONSULT_STATUS_MARKER_FREE


# ---------------------------------------------------------------------------
# 2 -- STRICT: the toggle wins, and STRICT is unchanged everywhere else
# ---------------------------------------------------------------------------

def test_strict_class_off_in_class_action_is_not_consulted():
    """The R-3 decision itself. A marker-filter implementation passes every other
    test in this file and fails exactly here -- at STRICT it would consult anyway,
    making the sub-toggle a dead control."""
    result = _run(
        _delete_only(),
        A3Config(sensitivity="strict", disabled_classes=(MARKER_DELETE,)),
    )
    assert result.consulted is False
    assert result.a3_consult_status.startswith(CONSULT_STATUS_DISABLED_CLASS_PREFIX)


def test_strict_routine_action_still_consults():
    """STRICT's defining behaviour survives: a marker-FREE routine action consults,
    even with classes switched off. The exclusion is scoped to actions that lie
    entirely inside a disabled class -- it is not a general quieting of STRICT."""
    result = _run(
        _routine(),
        A3Config(sensitivity="strict", disabled_classes=(MARKER_SPAWN,)),
        client_call=_consulting_call(),
    )
    assert result.consulted is True


def test_strict_mixed_markers_still_consult():
    result = _run(
        _delete_and_sweep(),
        A3Config(sensitivity="strict", disabled_classes=(MARKER_DELETE,)),
        client_call=_consulting_call(),
    )
    assert result.consulted is True


def test_strict_with_no_disabled_classes_is_byte_for_byte_the_old_behaviour():
    """Nobody who has not touched a sub-toggle sees any change at all."""
    for eset in (_routine(), _delete_only(), _delete_and_sweep(), _bash_action()):
        result = _run(eset, A3Config(sensitivity="strict"), client_call=_consulting_call())
        assert result.consulted is True


# ---------------------------------------------------------------------------
# 3 -- the fail-closed net is not excludable, by any route
# ---------------------------------------------------------------------------

def test_unreadable_action_consults_even_with_every_class_disabled():
    """An EffectSet the band table cannot read raises MARKER_FAILCLOSED. Switching
    off every switchable class must not quiet it -- that is the dark lane the design
    refuses to build."""
    from server.engine_rebuild.confinement.review_class_registry import toggleable_markers

    result = _run(
        _Unreadable(),
        A3Config(disabled_classes=tuple(sorted(toggleable_markers()))),
        client_call=_consulting_call(),
    )
    assert result.consulted is True


def test_failclosed_in_a_hand_built_denylist_is_still_consulted():
    """Defence in depth. Persistence coercion strips ``failclosed`` before it can be
    stored, so this can only arise from a caller constructing an A3Config directly --
    and the gate must not be the one place that trusts its input."""
    result = _run(
        _Unreadable(),
        A3Config(disabled_classes=(MARKER_FAILCLOSED,)),
        client_call=_consulting_call(),
    )
    assert result.consulted is True


def test_strict_unreadable_action_also_consults():
    result = _run(
        _Unreadable(),
        A3Config(sensitivity="strict", disabled_classes=(MARKER_FAILCLOSED, MARKER_SPAWN)),
        client_call=_consulting_call(),
    )
    assert result.consulted is True


# ---------------------------------------------------------------------------
# 4 -- rail R3 / census E5: the skip note is user-and-audit only
# ---------------------------------------------------------------------------

def test_skip_status_is_recorded_to_the_audit_stream(tmp_path):
    """The user's forensic record must be able to answer "why did nothing review
    this?" -- so the status reaches the audit sink."""
    from server.engine_rebuild.confinement.audit_log import AuditLog

    log = AuditLog(base_dir=tmp_path)
    log.record(
        "sess-e2s1",
        mode="auto", tool_name="file_delete", tier="SAFE_AUTO", never_auto=False,
        promoted=True, reason="r", resolved_path="/ws/x",
        a3_consult_status=CONSULT_STATUS_DISABLED_CLASS_PREFIX + MARKER_DELETE,
    )
    rows = log.entries("sess-e2s1")
    assert rows and rows[-1]["a3_consult_status"].startswith(
        CONSULT_STATUS_DISABLED_CLASS_PREFIX
    )


def test_skip_status_never_reaches_a_model_visible_tool_result():
    """Census E5 / rail R3, asserted STRUCTURALLY rather than by reading the
    dispatcher: the status is threaded to the audit recorder and to nothing else.

    Read at SOURCE -- every line of tool_dispatcher.py that mentions the status is
    either the local variable, its assignment from the review result, or the audit
    call. A future edit that hands it to ``_error`` or ``_ok`` reddens this."""
    import inspect

    from server.engine_rebuild import tool_dispatcher

    src = inspect.getsource(tool_dispatcher.dispatch_tool_use)
    mentions = [
        line.strip() for line in src.splitlines()
        if "a3_consult_status" in line and not line.strip().startswith("#")
    ]
    assert mentions, "expected the dispatcher to thread the consult status at all"
    for line in mentions:
        assert (
            line.startswith("a3_consult_status =")
            or line == "a3_consult_status=a3_consult_status,"
        ), (
            "the consult status reached a new site in dispatch_tool_use: "
            f"{line!r} -- it is AUDIT-ONLY (census E5); a model-readable skip note "
            "is the attacker's map of the dark lane"
        )


def test_skip_status_is_not_a_field_of_the_model_facing_result_block():
    """The other half: the ToolResultBlock the model receives has no field that
    could carry it."""
    from server.engine_rebuild.tool_dispatcher import ToolResultBlock

    assert not any(
        "consult" in f or "a3" in f
        for f in getattr(ToolResultBlock, "__dataclass_fields__", {})
    )


# ---------------------------------------------------------------------------
# 5 -- the auto-join seam's THIRD leg: an injected band row is excludable HERE
#
# Two legs were already pinned: an injected marker reaches the generated payload
# (test_e2_s1_review_class_registry) and it renders with a switch (test_security_tab).
# The third -- that the switch the user is then offered actually WORKS at the gate --
# was true only by shared code: ``_user_excluded_status`` and the payload builder
# both read ``toggleable_markers()``. "True by construction" is how a dead control
# ships: the day someone gives the gate its own idea of which classes are switchable,
# every future class silently becomes a switch that does nothing, and nothing here
# would have noticed. Spec named the gap; this closes it end-to-end.
#
# The injection uses the REAL extension mechanism (a new opaque-executor row in
# ``OPAQUE_SOURCE_MARKERS``) rather than a stubbed marker list, so what is proven is
# the path a fourth executor will actually take.
# ---------------------------------------------------------------------------

_INJECTED_MARKER = "opaque_source_e2s1_probe"
_INJECTED_TOOL = "e2s1_probe_executor"


@pytest.fixture()
def injected_band_row(monkeypatch):
    """A review dimension the registry has never heard of, added the way a real one
    would be. monkeypatch restores both the constant and the table on teardown."""
    from server.engine_rebuild import mode_policy
    from server.engine_rebuild.confinement import a3_band as band

    monkeypatch.setattr(band, "MARKER_OPAQUE_SOURCE_E2S1_PROBE", _INJECTED_MARKER,
                        raising=False)
    monkeypatch.setitem(band.OPAQUE_SOURCE_MARKERS, _INJECTED_TOOL, _INJECTED_MARKER)
    # realauto-a (649e9860a): auto mode cards a tool with no tier row before the
    # gate, so a real executor also gets bash's tier row, as a fourth one would.
    monkeypatch.setitem(mode_policy._TOOL_TIER, _INJECTED_TOOL, mode_policy.tool_tier("bash"))
    return _INJECTED_MARKER


def _injected_action() -> EffectSet:
    return EffectSet(_INJECTED_TOOL, (), (), (), False, ())


def test_an_injected_band_row_is_offered_as_a_switch(injected_band_row):
    """Leg one, restated here as the precondition the gate test depends on: the
    unknown class arrives toggleable, so the user IS handed a switch for it."""
    from server.engine_rebuild.confinement.review_class_registry import (
        build_review_classes_payload,
        toggleable_markers,
    )

    assert injected_band_row in toggleable_markers()
    # R4: an unclaimed marker reaches the payload as its own toggle GROUP of one, so
    # the row is found by group id -- which, for a placeholder, IS the marker.
    row = next(r for r in build_review_classes_payload(frozenset())
               if r["group_id"] == injected_band_row)
    assert row["markers"] == [injected_band_row]
    assert row["toggleable"] is True and row["enabled"] is True


def test_the_gate_honours_a_switch_on_an_injected_band_row(injected_band_row):
    """Leg three. The class the registry has no label for is nevertheless excluded
    at the consult gate when the user switches it off -- and the audit status names
    it, so the forensic record can answer "why did nothing review this?"."""
    result = _run(_injected_action(), A3Config(disabled_classes=(injected_band_row,)))
    assert result.consulted is False
    assert result.a3_consult_status.startswith(CONSULT_STATUS_DISABLED_CLASS_PREFIX)
    assert injected_band_row in result.a3_consult_status


def test_the_injected_row_still_consults_while_its_switch_is_on(injected_band_row):
    """The control pair. Without it the exclusion test would pass on a gate that
    skipped everything the registry could not name -- which is the opposite defect
    and a far worse one."""
    result = _run(_injected_action(), A3Config(), client_call=_consulting_call())
    assert result.consulted is True


def test_strict_also_honours_the_injected_row(injected_band_row):
    """R-3 says the toggle wins at BOTH sensitivities. A future class must inherit
    that, not just the STANDARD half."""
    result = _run(
        _injected_action(),
        A3Config(sensitivity="strict", disabled_classes=(injected_band_row,)),
    )
    assert result.consulted is False


def test_the_injected_row_does_not_carry_a_class_the_user_left_on(injected_band_row):
    """Entirely-within holds for unknown classes too: an action that trips the
    injected row AND a delete still consults with only the injected row off."""
    mixed = EffectSet(
        _INJECTED_TOOL, (Effect("/ws/x", "DELETE", "param"),), (), (), False, ()
    )
    result = _run(
        mixed,
        A3Config(disabled_classes=(injected_band_row,)),
        client_call=_consulting_call(),
    )
    assert result.consulted is True
