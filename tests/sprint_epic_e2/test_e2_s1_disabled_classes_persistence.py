"""e2-s1 Task 2 -- ``disabled_classes`` persistence (design sec-5 R-4).

The user's per-class review choices live as a DENYLIST in ``a3_overseer.json``,
written only by the existing consent-gated a3-config route. The denylist shape is
the load-bearing decision, not an implementation detail:

  * ABSENCE == ON. A marker the file never mentions is enabled, so a band row added
    next month ships enabled with zero migration. Pin P3 and rail R5 hold by
    construction rather than by a default somebody has to remember to write.

  * ONE FILE PER OWNER. A3-scoped state stays in ``a3_overseer.json`` (already in
    the rider-12 protected-path set and already agent-unwritable); nothing here
    lands in ``config.json``, which the model's own config tool can address.

Two rejection behaviours are deliberately DIFFERENT, and the difference is the
point:

  * A non-roster string ("typo", "; DROP TABLE") is garbage -> dropped on coercion.
    It cannot mean anything, so there is nothing to refuse.

  * A REAL but non-toggleable marker (``failclosed``) is a meaningful request for
    something the design forbids -> the route REFUSES the whole POST with a named
    error. Silently dropping it would leave the caller believing the fail-closed
    net was switched off. The UI can never send it (no toggle is rendered), so a
    POST that does is either a bug or an attempt -- both deserve a loud answer.

Coercion runs on the LOAD path too, so even a hand-edited or corrupt file cannot
put a non-toggleable class into the denylist.
"""
from __future__ import annotations

import json

import pytest

from server.engine_rebuild.confinement.a3_band import (
    MARKER_FAILCLOSED,
    MARKER_OPAQUE_SOURCE_REPL,
    MARKER_SPAWN,
)
from server.engine_rebuild.confinement.a3_config import (
    A3Config,
    A3_DISABLE_CONSENT_WORD,
    load_a3_config,
    plan_config_change,
    save_a3_config,
)
from server.engine_rebuild.confinement.review_class_registry import (
    build_review_classes_payload,
    group_for_marker,
    toggleable_markers,
)
from server.routes import engine_rebuild_security as sec


@pytest.fixture(autouse=True)
def _human_is_in_the_security_tab():
    """Every route test in this file is about PERSISTENCE, so it models the normal
    case: a human is in the Security tab driving the control.

    Added when Task 4 landed the staged-write gate -- without it these POSTs are
    correctly STAGED rather than applied, which is Task 4's contract, not a
    persistence failure. The staging store is process-global, so the reset also
    stops a neighbouring module's state from deciding this one's outcome."""
    sec._reset_security_staging_for_tests()
    sec._record_ui_interaction()
    yield
    sec._reset_security_staging_for_tests()


def _write_raw(relay, payload: dict) -> None:
    (relay / "a3_overseer.json").write_text(
        json.dumps(payload), encoding="utf-8"
    )


# ---------------------------------------------------------------------------
# 1 -- the field exists, defaults empty, and round-trips
# ---------------------------------------------------------------------------

def test_fresh_config_disables_nothing():
    assert A3Config().disabled_classes == ()


def test_round_trip_persists_a_disabled_class(tmp_path):
    relay = str(tmp_path)
    save_a3_config(relay, A3Config(disabled_classes=(MARKER_OPAQUE_SOURCE_REPL,)))
    assert load_a3_config(relay).disabled_classes == (MARKER_OPAQUE_SOURCE_REPL,)


def test_absent_key_in_a_legacy_file_reads_as_nothing_disabled(tmp_path):
    """A file written before this field existed must read as "all classes on" --
    the absence-==-ON rule applied to the migration case."""
    _write_raw(tmp_path, {"enabled": True, "reviewer_agent_id": "rev1"})
    assert load_a3_config(str(tmp_path)).disabled_classes == ()


def test_corrupt_denylist_value_reads_as_nothing_disabled(tmp_path):
    """Fail-safe direction: an unreadable denylist must not silently switch review
    OFF for anything. Anything that is not a list of strings reads as empty."""
    for junk in ("opaque_source_repl", 7, {"a": 1}, None):
        _write_raw(tmp_path, {"enabled": True, "disabled_classes": junk})
        assert load_a3_config(str(tmp_path)).disabled_classes == ()


# ---------------------------------------------------------------------------
# 2 -- coercion: garbage out, non-toggleable out, order stable
# ---------------------------------------------------------------------------

def test_non_roster_entries_are_dropped_on_load(tmp_path):
    _write_raw(tmp_path, {
        "enabled": True,
        "disabled_classes": [MARKER_SPAWN, "typo_marker", "", 42, None],
    })
    assert load_a3_config(str(tmp_path)).disabled_classes == (MARKER_SPAWN,)


def test_non_toggleable_marker_can_never_reach_the_persisted_denylist(tmp_path):
    """Even a hand-edited file cannot switch the fail-closed net off: coercion runs
    on the LOAD path, so the forbidden entry is gone before any consumer sees it."""
    _write_raw(tmp_path, {
        "enabled": True,
        "disabled_classes": [MARKER_FAILCLOSED, MARKER_SPAWN],
    })
    loaded = load_a3_config(str(tmp_path))
    assert MARKER_FAILCLOSED not in loaded.disabled_classes
    assert loaded.disabled_classes == (MARKER_SPAWN,)


def test_duplicates_collapse_and_order_is_stable(tmp_path):
    _write_raw(tmp_path, {
        "enabled": True,
        "disabled_classes": [MARKER_SPAWN, MARKER_OPAQUE_SOURCE_REPL, MARKER_SPAWN],
    })
    loaded = load_a3_config(str(tmp_path)).disabled_classes
    assert sorted(loaded) == list(loaded)                     # deterministic order
    assert len(loaded) == len(set(loaded)) == 2


# ---------------------------------------------------------------------------
# 3 -- plan_config_change: consent-free, None preserves, [] clears
# ---------------------------------------------------------------------------

def test_disabling_a_class_needs_no_typed_consent():
    """R-4: the sub-toggle carries the three-part warning modal with a confirm
    button, NOT the typed word. The typed phrase stays master-disable-only --
    eight typed rituals would ritualize the ritual away."""
    new, err = plan_config_change(
        A3Config(),
        enabled=None, reviewer_agent_id=None, consent=None,
        disabled_classes=[MARKER_SPAWN],
    )
    assert err is None
    assert new.disabled_classes == (MARKER_SPAWN,)


def test_none_preserves_a_prior_denylist():
    """Same asymmetry the sensitivity dial carries: an unrelated POST (a reviewer
    swap) must not silently re-enable classes the user switched off."""
    current = A3Config(disabled_classes=(MARKER_SPAWN,))
    new, err = plan_config_change(
        current, enabled=None, reviewer_agent_id="rev9", consent=None,
        disabled_classes=None,
    )
    assert err is None and new.disabled_classes == (MARKER_SPAWN,)


def test_empty_list_clears_the_denylist():
    """An explicit [] is a real instruction ("switch everything back on") and is
    distinguishable from None ("leave it alone")."""
    current = A3Config(disabled_classes=(MARKER_SPAWN,))
    new, err = plan_config_change(
        current, enabled=None, reviewer_agent_id=None, consent=None,
        disabled_classes=[],
    )
    assert err is None and new.disabled_classes == ()


def test_master_disable_still_requires_consent_even_alongside_a_class_change():
    """The consent-free class must not become a side door: bundling a sub-toggle
    change into a master-disable POST does not buy past the typed word."""
    new, err = plan_config_change(
        A3Config(enabled=True),
        enabled=False, reviewer_agent_id=None, consent=None,
        disabled_classes=[MARKER_SPAWN],
    )
    assert new is None and err == "a3_disable_consent_required"


# ---------------------------------------------------------------------------
# 4 -- the route: accepts, refuses the non-toggleable, publishes the payload
# ---------------------------------------------------------------------------

def test_route_persists_a_disabled_class(tmp_path):
    from server.routes.engine_rebuild import _apply_a3_config

    relay = str(tmp_path)
    status, body = _apply_a3_config(
        {"disabled_classes": [MARKER_OPAQUE_SOURCE_REPL]}, relay
    )
    assert status == 200
    assert body["disabled_classes"] == [MARKER_OPAQUE_SOURCE_REPL]
    assert load_a3_config(relay).disabled_classes == (MARKER_OPAQUE_SOURCE_REPL,)


def test_route_refuses_a_non_toggleable_marker_and_changes_nothing(tmp_path):
    from server.routes.engine_rebuild import _apply_a3_config

    relay = str(tmp_path)
    save_a3_config(relay, A3Config(disabled_classes=(MARKER_SPAWN,)))
    status, body = _apply_a3_config(
        {"disabled_classes": [MARKER_FAILCLOSED]}, relay
    )
    assert status == 400
    assert body["error"] == "a3_class_not_toggleable"
    assert body["field"] == "disabled_classes"
    assert MARKER_FAILCLOSED in body.get("hint", "")
    # nothing applied -- not even the parts of the POST that were valid
    assert load_a3_config(relay).disabled_classes == (MARKER_SPAWN,)


def test_route_refuses_the_whole_post_not_just_the_bad_entry(tmp_path):
    """A partially-applied safety POST is the worst outcome: the caller is told
    "no" while some of what they asked for happened anyway."""
    from server.routes.engine_rebuild import _apply_a3_config

    relay = str(tmp_path)
    status, _ = _apply_a3_config(
        {"disabled_classes": [MARKER_SPAWN, MARKER_FAILCLOSED]}, relay
    )
    assert status == 400
    assert load_a3_config(relay).disabled_classes == ()


def test_route_drops_garbage_entries_without_failing_the_post(tmp_path):
    from server.routes.engine_rebuild import _apply_a3_config

    relay = str(tmp_path)
    status, body = _apply_a3_config(
        {"disabled_classes": [MARKER_SPAWN, "not_a_marker"]}, relay
    )
    assert status == 200
    assert body["disabled_classes"] == [MARKER_SPAWN]


def test_route_body_publishes_the_generated_review_class_payload(tmp_path):
    """The UI renders what the server returns (sec-14 honest-capability): the GET
    body carries the generated rows, so the tab never inventories them client-side.

    RE-ORACLED AT R4. A denylist naming ONE member of a group no longer reads as that
    switch being off, because it is not: the group's other markers are still consulted.
    ``MARKER_SPAWN`` and ``MARKER_OPAQUE_SOURCE_REPL`` are BOTH members of the command
    group now, so the honest report for this exact config is MIXED -- which is the
    third position R4 added precisely for a denylist written before the merge."""
    from server.routes.engine_rebuild import _a3_config_body

    body = _a3_config_body(A3Config(disabled_classes=(MARKER_SPAWN,)), str(tmp_path))
    rows = {r["group_id"]: r for r in body["review_classes"]}
    assert set(rows) == {r["group_id"] for r in build_review_classes_payload(())}

    command_group = group_for_marker(MARKER_SPAWN)
    assert group_for_marker(MARKER_OPAQUE_SOURCE_REPL).group_id \
        == command_group.group_id
    assert rows[command_group.group_id]["mixed"] is True
    assert rows[command_group.group_id]["enabled"] is False
    assert body["disabled_classes"] == [MARKER_SPAWN]


def test_a_group_reads_off_only_when_every_member_is_denied(tmp_path):
    """The other half of the re-oracle above, and the one that keeps ``mixed`` from
    quietly becoming the answer to everything: write the WHOLE group into the denylist
    and the switch reads off, unmixed."""
    from server.routes.engine_rebuild import _a3_config_body

    command_group = group_for_marker(MARKER_SPAWN)
    body = _a3_config_body(
        A3Config(disabled_classes=tuple(command_group.markers)), str(tmp_path)
    )
    row = next(
        r for r in body["review_classes"]
        if r["group_id"] == command_group.group_id
    )
    assert row["enabled"] is False and row["mixed"] is False


# ---------------------------------------------------------------------------
# 5 -- pin P3 stated as behaviour, not as a default value
# ---------------------------------------------------------------------------

def test_a_roster_marker_absent_from_the_file_is_enabled(tmp_path):
    """The by-construction default: load a file that mentions exactly one class,
    and every OTHER live class reads enabled -- including one the file has never
    heard of.

    R4: "other" is now measured per SWITCH. A marker sharing a switch with the denied
    one is not "another class that defaults ON" -- its switch is mixed, and asserting
    otherwise would demand the payload call a partly-removed protection fully on."""
    _write_raw(tmp_path, {"enabled": True, "disabled_classes": [MARKER_SPAWN]})
    cfg = load_a3_config(str(tmp_path))
    rows = {
        r["group_id"]: r
        for r in build_review_classes_payload(cfg.disabled_classes)
    }
    touched = group_for_marker(MARKER_SPAWN).group_id
    for marker in toggleable_markers() - {MARKER_SPAWN}:
        group_id = group_for_marker(marker).group_id
        if group_id == touched:
            continue
        assert rows[group_id]["enabled"] is True, f"{marker} did not default ON"
