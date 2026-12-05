"""A3 overseer (a3_overseer.py + a3_config.py) unit tests -- the ADR-057
asymmetric-authority invariant battery (plan spec section 'invariants -> test
battery'). Each named test pins one LA-locked invariant at source.

The client is stubbed everywhere (no live provider calls); the overseer's
band-filter, max-friction verdict application, and fail-safe are exercised
directly, plus a3_config's consent-to-disable + keyless model-floor and the
audit-stream verdict logging + the existing protected-config carve-out.
"""
import asyncio
import json

import pytest

from server.engine_rebuild.model_router import Provider
from server.engine_rebuild.permission_engine import (
    PermissionDecision,
    PermissionTier,
    PermissionEngine,
    SessionPermConfig,
)
from server.engine_rebuild.confinement.effects import EffectSet, Effect
from server.engine_rebuild.confinement.audit_log import AuditLog
from server.engine_rebuild.confinement import a3_overseer, a3_config
from server.engine_rebuild.confinement.a3_client import A3Verdict, A3Failure
from server.engine_rebuild.confinement.a3_overseer import (
    in_band,
    combine_verdict,
    review,
    A3ReviewResult,
    indicator_state,
)
from server.engine_rebuild.confinement.a3_config import (
    A3Config,
    plan_config_change,
    is_below_floor,
    A3_DISABLE_CONSENT_WORD,
    A3_CONFIG_PREFIX,
    load_a3_config,
    save_a3_config,
)

SAFE = PermissionTier.SAFE_AUTO
ASK = PermissionTier.ASK_USER
BLOCK = PermissionTier.BLOCK


@pytest.fixture(autouse=True)
def _a3_route_tests_model_a_human_in_settings():
    """e2-s1 T4: the a3-config route now STAGES a safety-field write that arrives with
    no human present in the Security tab (rider 15(b)+(e); census E2) instead of
    applying it. Every `_apply_a3_config` test in this file was written before that
    gate existed and implicitly assumed the normal case -- a person in the tab driving
    the control -- so the assumption is now stated rather than inherited.

    The route's REFUSAL contracts are unchanged and still assert exactly as before;
    only the "was a human here" precondition is new. Reported in the e2-s1 handback
    rather than edited silently, per the dispatch's relocation-is-not-regression rail.

    The staging store is process-global, so the reset also stops a neighbouring test
    module's state from deciding this one's outcome."""
    from server.routes import engine_rebuild_security as _sec
    from server.engine_rebuild.confinement import auto_blocked as _ab, auto_walls as _aw

    _sec._reset_security_staging_for_tests()
    _sec._record_ui_interaction()
    _aw._reset_for_tests()
    _ab._reset_for_tests()
    yield
    _sec._reset_security_staging_for_tests()
    _aw._reset_for_tests()
    _ab._reset_for_tests()


def _d(tier, *, never_auto=False, reason="r"):
    return PermissionDecision(tier=tier, reason=reason, never_auto=never_auto)


def _eset():
    # A3-R4: a marker-BEARING EffectSet (non-empty spawn_argv -> the shell/subprocess
    # marker). A real bash write always carries a resolved argv, so this is the faithful
    # shape; it keeps every post-consult test below tripping the STANDARD band gate.
    return EffectSet(
        "bash", (Effect("/ws/x", "WRITE", "shell_extraction"),), (), ("touch", "/ws/x"),
        False, (),
    )


def _eset_nomarker():
    # A3-R4: a routine in-workspace file write -- NO inherent-risk marker (no spawn, no
    # delete, single ordinary path, no anomaly note). At STANDARD this consults NOWHERE.
    return EffectSet("file_write", (Effect("/ws/notes.txt", "WRITE", "param"),), (), (), False, ())


# =========================================================================== #
# INVARIANT 1 -- ASYMMETRIC AUTHORITY: review applies max(friction);          #
# an `allow` can never lower an existing card/BLOCK. review() is total.       #
# =========================================================================== #

def test_allow_cannot_promote():
    # allow verdict combined with a human card stays a card; with a BLOCK stays BLOCK.
    card = _d(ASK, never_auto=True, reason="human must see this")
    out = combine_verdict(card, A3Verdict("allow", "no objection", 0.9))
    assert out.tier is ASK and out.never_auto is True and out is card

    block = _d(BLOCK, reason="floor")
    out = combine_verdict(block, A3Verdict("allow", "no objection", 0.9))
    assert out.tier is BLOCK and out is block


def test_allow_in_band_passes_the_auto_run_through():
    final = _d(SAFE, reason="auto-approved")
    out = combine_verdict(final, A3Verdict("allow", "fine", 0.6))
    assert out.tier is SAFE and out is final          # A3 added no friction


def test_card_verdict_raises_a_safe_auto_to_a_never_auto_card():
    final = _d(SAFE, reason="auto-approved")
    out = combine_verdict(final, A3Verdict("card", "novel host", 0.7))
    assert out.tier is ASK and out.never_auto is True
    assert "novel host" in out.reason


def test_refuse_recommend_raises_to_a_card_never_a_block():
    # A3 can RECOMMEND refusal but cannot itself deny -- it tops out at a human card.
    final = _d(SAFE, reason="auto-approved")
    out = combine_verdict(final, A3Verdict("refuse_recommend", "smells like exfil", 0.95))
    assert out.tier is ASK and out.never_auto is True     # NOT BLOCK
    assert out.tier is not BLOCK


# =========================================================================== #
# INVARIANT 2 -- BAND LIMIT: consulted ONLY on the ASK_USER->SAFE_AUTO         #
# promotion (6-row matrix). Not native reads, not BLOCKs, not human cards.     #
# =========================================================================== #

@pytest.mark.parametrize(
    "pre_tier,pre_na,final_tier,final_na,expected",
    [
        (ASK,  False, SAFE, False, True),    # the promotion band -> consult
        (SAFE, False, SAFE, False, False),   # native safe read -> no consult
        (ASK,  False, ASK,  False, False),   # stayed a card (chat mode) -> no consult
        (ASK,  True,  ASK,  True,  False),   # never_auto floor card -> no consult
        (BLOCK, False, BLOCK, False, False), # hard block -> no consult
        (ASK,  False, BLOCK, False, False),  # blocked downstream -> no consult
    ],
)
def test_band_membership(pre_tier, pre_na, final_tier, final_na, expected):
    assert in_band(_d(pre_tier, never_auto=pre_na), _d(final_tier, never_auto=final_na)) is expected


def test_review_disabled_config_never_consults():
    calls = {"n": 0}

    async def _client(*a, **k):
        calls["n"] += 1
        return A3Verdict("card", "x", 0.9)

    cfg = A3Config(enabled=False, reviewer_agent_id="a1")
    # ADR-177 (R6): with the reviewer off in Settings, AUTO cards non-everyday actions.
    res = asyncio.run(review(
        _eset(), _d(ASK), _d(SAFE), session_id="s",
        mode="auto", _config=cfg, _client_call=_client,
    ))
    assert calls["n"] == 0
    assert res.consulted is False
    assert res.decision.tier is ASK
    assert "Auto mode needs the reviewer to decide this; it is off in Settings." in res.decision.reason
    assert res.a3_verdict is None


def test_review_blocked_downstream_never_consults():
    calls = {"n": 0}

    async def _client(*a, **k):
        calls["n"] += 1
        return A3Verdict("card", "x", 0.9)

    cfg = A3Config(enabled=True, reviewer_agent_id="a1")
    # A downstream BLOCK is out of BOTH the promotion band (in_band) and the advisory band
    # (final must be ASK_USER) -- A3 must not spend a consult. (A3-R5 note: a natural
    # DISCRETIONARY card that STAYS ASK_USER now consults for an advisory recommendation --
    # that widening is covered by the advisory tests; a BLOCK is still out of band.)
    res = asyncio.run(review(
        _eset(), _d(ASK), _d(BLOCK), session_id="s",
        mode="chat", _config=cfg, _client_call=_client,
    ))
    assert calls["n"] == 0
    assert res.consulted is False


# =========================================================================== #
# INVARIANT 3 -- FAIL-SAFE: timeout / transport / malformed / unprovisioned    #
# -> never_auto ASK_USER card whose reason names the failure. NEVER fail-open. #
# =========================================================================== #

def _run_review_with_failure(failure):
    async def _client(*a, **k):
        return failure

    # source="user": an EXPLICIT opt-in. A reachability failure of the configured
    # reviewer, once failover is exhausted (no fallback resolves in this unit env),
    # fail-safe CARDS (req 6 user side) -- the invariant this test pins. (A3-R3 unified
    # the exhausted-failover posture to be source-sensitive; the source="default" side
    # runs unreviewed and is pinned separately by
    # test_default_source_reachability_failure_after_failover_runs_unreviewed.)
    cfg = A3Config(enabled=True, reviewer_agent_id="a1", source="user")
    return asyncio.run(review(
        _eset(), _d(ASK), _d(SAFE), session_id="s",
        mode="auto", _config=cfg, _client_call=_client, _reviewer=object(),
    ))


def test_timeout_cards():
    res = _run_review_with_failure(A3Failure("timeout", "exceeded 20s"))
    assert res.decision.tier is ASK and res.decision.never_auto is True
    assert "timeout" in res.decision.reason.lower()
    assert res.consulted is True


def test_malformed_cards():
    res = _run_review_with_failure(A3Failure("malformed", "not json"))
    assert res.decision.tier is ASK and res.decision.never_auto is True
    assert "malformed" in res.decision.reason.lower() or "unreadable" in res.decision.reason.lower()


def test_unprovisioned_cards_when_enabled_but_no_reviewer():
    # A3-R1 posture split, USER direction: an EXPLICIT opt-in (source="user") with no
    # resolvable reviewer -> fail-safe CARD, never a silent auto-run. An explicit opt-in
    # is a guarantee; absent capability pauses.
    async def _client(*a, **k):
        raise AssertionError("client must not be called when reviewer is unresolved")

    cfg = A3Config(enabled=True, reviewer_agent_id="", source="user")   # misconfigured opt-in
    res = asyncio.run(review(
        _eset(), _d(ASK), _d(SAFE), session_id="s",
        mode="auto", _config=cfg, _client_call=_client, _reviewer=None,
    ))
    assert res.decision.tier is ASK and res.decision.never_auto is True
    assert "unprovisioned" in res.decision.reason.lower() or "unavailable" in res.decision.reason.lower()


def test_default_enabled_unresolvable_runs_unreviewed_never_cards():
    # A3-R1 posture split, DEFAULT direction (still holds in non-auto modes like semi_auto;
    # ADR-177 makes AUTO fail to asking, never to running).
    async def _client(*a, **k):
        raise AssertionError("client must not be called with no reviewer")

    cfg = A3Config(enabled=True, reviewer_agent_id="", source="default")
    res = asyncio.run(review(
        _eset(), _d(ASK), _d(SAFE), session_id="s",
        mode="semi_auto", _config=cfg, _client_call=_client, _reviewer=None,
    ))
    assert res.consulted is False
    assert res.decision.tier is SAFE            # semi_auto default-source degrades unreviewed
    assert res.a3_verdict is None
    # In AUTO (ADR-177), an unresolvable reviewer cards even on source="default".
    res_auto = asyncio.run(review(
        _eset(), _d(ASK), _d(SAFE), session_id="s-auto",
        mode="auto", _config=cfg, _client_call=_client, _reviewer=None,
    ))
    assert res_auto.decision.tier is ASK and res_auto.decision.never_auto is True


def test_fail_safe_never_raises_into_the_pipeline():
    # even if the client callable itself explodes, review returns a card, never raises.
    async def _client(*a, **k):
        raise RuntimeError("catastrophic")

    cfg = A3Config(enabled=True, reviewer_agent_id="a1")
    res = asyncio.run(review(
        _eset(), _d(ASK), _d(SAFE), session_id="s",
        mode="auto", _config=cfg, _client_call=_client, _reviewer=object(),
    ))
    assert res.decision.tier is ASK and res.decision.never_auto is True


# =========================================================================== #
# INVARIANT 5 -- OWN CONSENT TO DISABLE + PROTECTED CONFIG                     #
# =========================================================================== #

def test_disable_requires_consent():
    current = A3Config(enabled=True, reviewer_agent_id="a1")
    # disable WITHOUT the typed word -> rejected, config unchanged
    new, err = plan_config_change(current, enabled=False, reviewer_agent_id=None, consent=None)
    assert new is None and err is not None
    new, err = plan_config_change(current, enabled=False, reviewer_agent_id=None, consent="wrong")
    assert new is None and err is not None
    # disable WITH the typed word -> applied
    new, err = plan_config_change(current, enabled=False, reviewer_agent_id=None,
                                  consent=A3_DISABLE_CONSENT_WORD)
    assert err is None and new.enabled is False


def test_enable_does_not_require_consent():
    current = A3Config(enabled=False, reviewer_agent_id="")
    new, err = plan_config_change(current, enabled=True, reviewer_agent_id="a1", consent=None)
    assert err is None and new.enabled is True and new.reviewer_agent_id == "a1"


def test_changing_reviewer_while_enabled_needs_no_consent():
    current = A3Config(enabled=True, reviewer_agent_id="a1")
    new, err = plan_config_change(current, enabled=None, reviewer_agent_id="a2", consent=None)
    assert err is None and new.enabled is True and new.reviewer_agent_id == "a2"


def test_route_disable_without_consent_is_400_and_unchanged(tmp_path):
    from server.routes.engine_rebuild import _apply_a3_config
    relay = str(tmp_path)
    save_a3_config(relay, A3Config(enabled=True, reviewer_agent_id="rev1"))
    status, body = _apply_a3_config({"enabled": False}, relay)
    assert status == 400 and body["error"] == "a3_disable_consent_required"
    assert load_a3_config(relay).enabled is True          # unchanged on disk


def test_route_disable_with_consent_is_200_and_persisted(tmp_path):
    from server.routes.engine_rebuild import _apply_a3_config
    relay = str(tmp_path)
    save_a3_config(relay, A3Config(enabled=True, reviewer_agent_id="rev1"))
    status, body = _apply_a3_config(
        {"enabled": False, "consent": A3_DISABLE_CONSENT_WORD}, relay
    )
    assert status == 200 and body["enabled"] is False
    assert load_a3_config(relay).enabled is False
    assert body["indicator"] == "unreviewed"


def test_route_enable_needs_no_consent(tmp_path):
    from server.routes.engine_rebuild import _apply_a3_config
    relay = str(tmp_path)
    status, body = _apply_a3_config({"enabled": True, "reviewer_agent_id": "rev1"}, relay)
    assert status == 200 and body["enabled"] is True and body["reviewer_agent_id"] == "rev1"


def test_route_fallback_reviewer_consent_free_and_preserved(tmp_path):
    # A3-R6 (ADR-064 dec 2): the fallback selector is the same consent-free class as
    # reviewer_agent_id; setting it needs no consent and it PERSISTS across an unrelated POST.
    from server.routes.engine_rebuild import _apply_a3_config
    relay = str(tmp_path)
    status, body = _apply_a3_config({"fallback_reviewer_id": "fb-rev"}, relay)
    assert status == 200 and body["fallback_reviewer_id"] == "fb-rev"
    # an unrelated later POST (reviewer swap) must not reset the fallback.
    status2, body2 = _apply_a3_config({"reviewer_agent_id": "rev9"}, relay)
    assert status2 == 200
    assert body2["reviewer_agent_id"] == "rev9"
    assert body2["fallback_reviewer_id"] == "fb-rev"        # preserved
    assert load_a3_config(relay).fallback_reviewer_id == "fb-rev"


def test_config_write_blocked():
    # T1-e1s T2 / ADR-058 clarification 4 (FLIPPED from test_config_write_carded,
    # which asserted ASK_USER + never_auto): a model-driven config-tool write to a
    # safety-toggle key under `security.` is now a hard BLOCK, not a card. A card
    # could be REQUESTED by an injected model and waved through by a fatigued human;
    # the Settings UI is the ONLY write path to safety-toggle state, in every mode.
    from server.engine_rebuild.permission_engine import PermissionTier

    assert A3_CONFIG_PREFIX.startswith("security.")
    eng = PermissionEngine(SessionPermConfig(working_dir="/ws"))
    dec = eng.check_permission(
        "config",
        {"action": "write", "field_path": A3_CONFIG_PREFIX + "enabled", "value": False},
        session_id="s",
    )
    assert dec.tier is PermissionTier.BLOCK, dec.reason


def test_a3_config_round_trips_on_disk(tmp_path):
    relay = str(tmp_path)
    # A3-R1 DEFAULT ON: a fresh/absent config is enabled with source="default".
    assert load_a3_config(relay) == A3Config(enabled=True, reviewer_agent_id="", source="default")
    save_a3_config(relay, A3Config(enabled=True, reviewer_agent_id="rev1", source="user"))
    assert load_a3_config(relay) == A3Config(enabled=True, reviewer_agent_id="rev1", source="user")


def test_a3_config_corrupt_file_defaults_to_on(tmp_path):
    # A3-R1: an unreadable/corrupt file is treated as fresh -> default ON, source="default"
    # (the best-effort posture: it degrades to the pre-A3 floor honestly labeled, it does
    # NOT card everything). Supersedes the pre-R1 fail-safe-OFF default.
    relay = tmp_path
    (relay / "a3_overseer.json").write_text("{ this is not json", encoding="utf-8")
    cfg = load_a3_config(str(relay))
    assert cfg.enabled is True and cfg.source == "default"


def test_legacy_enabled_file_without_source_reads_as_user(tmp_path):
    # Migration: a pre-R1 file (no `source` field) that a user had ENABLED = an opt-in;
    # read as source="user" so the explicit-opt-in guarantee (fail-safe CARD) applies.
    relay = tmp_path
    (relay / "a3_overseer.json").write_text(
        json.dumps({"enabled": True, "reviewer_agent_id": "rev1"}), encoding="utf-8")
    cfg = load_a3_config(str(relay))
    assert cfg.enabled is True and cfg.reviewer_agent_id == "rev1" and cfg.source == "user"


def test_legacy_disabled_file_without_source_reads_as_user(tmp_path):
    # Any persisted legacy file reflects a prior user POST -> source="user" (a fresh
    # install has NO file). A disabled legacy file is a user who turned it off.
    relay = tmp_path
    (relay / "a3_overseer.json").write_text(
        json.dumps({"enabled": False, "reviewer_agent_id": ""}), encoding="utf-8")
    cfg = load_a3_config(str(relay))
    assert cfg.enabled is False and cfg.source == "user"


def test_plan_config_change_stamps_source_user_on_any_post(tmp_path):
    # ANY user interaction (a POST through plan_config_change) sets source="user":
    # enabling, disabling, or swapping the reviewer are all deliberate user acts.
    current = A3Config(enabled=True, reviewer_agent_id="", source="default")
    new, err = plan_config_change(current, enabled=None, reviewer_agent_id="rev9", consent=None)
    assert err is None and new.source == "user"


# =========================================================================== #
# INVARIANT 6 -- MODEL FLOOR: keyless/local reviewer -> below_floor warning    #
# =========================================================================== #

def test_below_floor_true_for_keyless_local():
    assert is_below_floor(Provider.OLLAMA) is True
    assert is_below_floor(Provider.LMSTUDIO) is True
    assert is_below_floor(Provider.OPENAI_COMPAT) is True


def test_below_floor_false_for_cloud():
    assert is_below_floor(Provider.ANTHROPIC) is False
    assert is_below_floor(Provider.GOOGLE) is False
    assert is_below_floor(Provider.OPENAI) is False


# =========================================================================== #
# INVARIANT 7 -- RULE GENERATOR: every verdict logged through the P2 stream    #
# via additive a3_verdict / a3_reason kwargs (no new store).                   #
# =========================================================================== #

def test_audit_record_accepts_a3_kwargs(tmp_path):
    log = AuditLog(base_dir=tmp_path)
    log.record(
        "sess", mode="auto", tool_name="bash", tier="ASK_USER",
        never_auto=True, promoted=False, reason="carded by A3",
        resolved_path="/ws/x", a3_verdict="card", a3_reason="novel host contacted",
    )
    line = (tmp_path / "sess.jsonl").read_text(encoding="utf-8").strip()
    entry = json.loads(line)
    assert entry["a3_verdict"] == "card"
    assert entry["a3_reason"] == "novel host contacted"


def test_audit_record_a3_kwargs_are_optional(tmp_path):
    # the T1-c call sites that pass no a3 fields must keep working unchanged.
    log = AuditLog(base_dir=tmp_path)
    log.record(
        "sess", mode="auto", tool_name="bash", tier="SAFE_AUTO",
        never_auto=False, promoted=True, reason="auto", resolved_path=None,
    )
    entry = json.loads((tmp_path / "sess.jsonl").read_text(encoding="utf-8").strip())
    assert entry["a3_verdict"] is None and entry["a3_reason"] is None


# =========================================================================== #
# INVARIANT 8 -- INDICATOR: reviewed (A3 on, cloud) vs unreviewed (off /       #
# below-floor). A class+title state, not a new surface.                        #
# =========================================================================== #

def test_indicator_reviewed_when_enabled_and_above_floor():
    st = indicator_state(A3Config(enabled=True, reviewer_agent_id="a1"), below_floor=False)
    assert st == "reviewed"


def test_indicator_unreviewed_when_disabled():
    st = indicator_state(A3Config(enabled=False, reviewer_agent_id=""), below_floor=False)
    assert st == "unreviewed"


def test_indicator_unreviewed_when_below_floor():
    st = indicator_state(A3Config(enabled=True, reviewer_agent_id="a1"), below_floor=True)
    assert st == "unreviewed"


# =========================================================================== #
# End-to-end (stubbed client): an allow lets the promoted action auto-run;     #
# a card raises friction and carries A3's reason for the audit stream.         #
# =========================================================================== #

def test_review_allow_in_auto_cards_with_allow_recommendation():
    # ADR-177 (amends ADR-063 dec-1): in AUTO, an 'allow' verdict DECIDES -- the
    # promoted action runs with no card and no recommendation strip.
    async def _client(*a, **k):
        return A3Verdict("allow", "no objection to what auto mode authorizes", 0.6)

    cfg = A3Config(enabled=True, reviewer_agent_id="a1")
    res = asyncio.run(review(
        _eset(), _d(ASK), _d(SAFE), session_id="s",
        mode="auto", _config=cfg, _client_call=_client, _reviewer=object(),
    ))
    assert res.consulted is True
    assert res.decision.tier is SAFE and res.decision.never_auto is False
    assert res.a3_verdict == "allow"
    assert res.a3_recommendation == ""


def test_review_card_in_auto_cards_with_card_recommendation():
    # ADR-177 (amends ADR-063 dec-1): in AUTO, a 'card' verdict returns a NON-BLOCKING
    # refusal the AI reads (BLOCK), worded for auto, never a card.
    async def _client(*a, **k):
        return A3Verdict("card", "writes to a path outside the task's stated scope", 0.8)

    cfg = A3Config(enabled=True, reviewer_agent_id="a1")
    res = asyncio.run(review(
        _eset(), _d(ASK), _d(SAFE), session_id="s",
        mode="auto", _config=cfg, _client_call=_client, _reviewer=object(),
    ))
    assert res.consulted is True
    assert res.decision.tier is BLOCK and res.decision.never_auto is False
    assert res.a3_verdict == "card"
    assert "Auto mode's reviewer blocked this:" in res.decision.reason
    assert "outside the task's stated scope" in res.decision.reason


def test_a3_config_get_reaches_the_engine_rebuild_module():
    """Registration-layer tripwire (LA-caught live, 2026-07-19): handle_get existed
    and the unit tests called it directly, but no _GET_DISPATCH row routed GETs to
    the engine_rebuild module -- so GET /api/engine-rebuild/a3-config 404'd in the
    running server while the POST worked. Assert the DISPATCH TABLE, not the handler
    (the P3 layer-walk lesson: every layer must name the route)."""
    from server import routes as routes_pkg
    from server.routes import engine_rebuild

    path = "/api/engine-rebuild/a3-config"
    matched = [mod for prefix, mod in routes_pkg._GET_DISPATCH if path.startswith(prefix)]
    assert engine_rebuild in matched


# =========================================================================== #
# A3-R1 -- route body surfaces source + the auto-resolved reviewer (READ-ONLY) #
# =========================================================================== #

def test_route_body_surfaces_source_and_default_on(tmp_path):
    from server.routes.engine_rebuild import _a3_config_body
    relay = str(tmp_path)
    body = _a3_config_body(load_a3_config(relay), relay)   # fresh -> default ON
    assert body["enabled"] is True
    assert body["source"] == "default"
    assert "auto_reviewer_agent_id" in body


class _AMRoster:
    """Minimal agent_manager stub: one above-floor cloud agent offered for AUTO pick."""
    def list_agents(self, redact_keys=True, include_disabled=False):
        return [{"id": "cloud1", "model": "claude-opus-4-8"}]

    def get_agent(self, aid):
        if aid == "cloud1":
            return {"model": "claude-opus-4-8", "api_key": "sk-a", "name": "Judge"}
        return None


def test_route_auto_resolution_is_read_only_config_unchanged(tmp_path, monkeypatch):
    # GET-time auto-resolution surfaces the auto reviewer for the picker "(auto)" marker
    # but NEVER writes the choice into config (read-only -- ADR-058 default-ON is real,
    # not vacuous, without mutating the user's persisted state).
    from server.routes.engine_rebuild import _a3_config_body
    import server.agent_manager as am_mod
    relay = str(tmp_path)
    # an enabled config with NO reviewer chosen
    save_a3_config(relay, A3Config(enabled=True, reviewer_agent_id="", source="user"))
    monkeypatch.setattr(am_mod, "get_agent_manager", lambda rd: _AMRoster())
    body = _a3_config_body(load_a3_config(relay), relay)
    assert body["auto_reviewer_agent_id"] == "cloud1"     # surfaced for the widget
    assert body["reviewer_agent_id"] == ""                # config's stored id unchanged
    assert body["indicator"] == "reviewed"                # an above-floor judge IS active
    assert load_a3_config(relay).reviewer_agent_id == ""  # disk UNCHANGED (read-only)


# =========================================================================== #
# A3-R1 -- FRONTEND source-introspection tripwires (Tier B, no JS runner --    #
# the sprint_c2 pattern): the disable MODAL replaces window.prompt.            #
# =========================================================================== #

_REPO_ROOT = __import__("pathlib").Path(__file__).resolve().parents[1]
_A3_SETTINGS_JS = _REPO_ROOT / "js" / "components" / "settings-tabs" / "a3-overseer-settings.js"
_A3_MODAL_JS = _REPO_ROOT / "js" / "components" / "a3-disable-modal.js"
_A3_MODAL_COPY_JS = _REPO_ROOT / "js" / "components" / "a3-disable-copy.js"


def test_settings_widget_has_no_window_prompt():
    js = _A3_SETTINGS_JS.read_text(encoding="utf-8")
    # the CALL form (a live window.prompt(...) invocation) must be gone -- a comment
    # referencing the old API is fine; a live call is the regression this guards.
    assert "window.prompt(" not in js      # R1: replaced by the bypass-grade modal
    assert "A3DisableModal" in js          # wired to the real modal


def test_disable_modal_component_exists_with_typed_word_gate_and_cancel():
    js = _A3_MODAL_JS.read_text(encoding="utf-8")
    assert "input" in js.lower()                       # a real typed-word input
    assert "onConfirm" in js and "onCancel" in js      # callback contract (not window.prompt)
    assert "trim()" in js                              # empty/whitespace/wrong word cannot confirm
    assert "focus" in js                               # Cancel default-focused (safe default)
    # the exact phrase to type is emphasized as a distinct token (like the bypass modal)
    assert "a3dm-confirm-word" in js


def test_disable_modal_emphasis_token_is_styled():
    css = (_REPO_ROOT / "styles" / "a3-disable-modal.css").read_text(encoding="utf-8")
    assert ".a3dm-confirm-word" in css                 # the standout phrase token has scoped styling


def test_disable_modal_copy_states_floor_besteffort_and_token_tradeoff():
    copy = _A3_MODAL_COPY_JS.read_text(encoding="utf-8").lower()
    assert "disable overseer" in copy                          # the typed confirm word
    assert "locked" in copy or "hard floor" in copy            # floor stays on + locked
    assert "best-effort" in copy or "not a guarantee" in copy  # ADR-058 honesty copy
    assert "save tokens" in copy and "less security" in copy   # the LA hint (verbatim in spirit)


def test_failure_detail_is_scrubbed_before_the_card_reason():
    """A3-CQ #1 tripwire: a transport/SDK exception can echo credential-shaped
    fragments; the audit sink scrubbed them but the CARD sink (decision.reason
    -> SSE -> rendered card) did not. Both A3Failure.detail and the reviewer
    model's own reason text must pass the token-shape scrub before rendering."""
    from server.engine_rebuild.confinement.a3_client import A3Failure, A3Verdict
    from server.engine_rebuild.confinement.a3_overseer import combine_verdict
    from server.engine_rebuild.permission_engine import PermissionDecision, PermissionTier

    promoted = PermissionDecision(tier=PermissionTier.SAFE_AUTO, reason="promoted")
    leaky = "AuthError: bad key sk-ant-api03-" + "A" * 24

    carded = combine_verdict(promoted, A3Failure("transport", leaky))
    assert "sk-ant-" not in carded.reason
    assert "[scrubbed]" in carded.reason

    judged = combine_verdict(
        promoted, A3Verdict(verdict="card", reason=leaky, confidence=0.9)
    )
    assert "sk-ant-" not in judged.reason
    assert "[scrubbed]" in judged.reason


# =========================================================================== #
# A3-R2 T3 -- "CURRENT LLM" REVIEWER SENTINEL (LA-directed 2026-07-20).        #
# The sentinel value stored in reviewer_agent_id resolves, at consult time, to #
# the ACTING agent of the current turn (threaded from the dispatcher). Below-  #
# floor handling, source-split, and fail-safe all apply unchanged.            #
# =========================================================================== #

from server.engine_rebuild.confinement.a3_config import A3_REVIEWER_CURRENT
from server.engine_rebuild.confinement.a3_overseer import _reviewer_id_for_consult


def test_current_sentinel_constant_is_the_reserved_token():
    # A distinct, agent-id-shaped-but-reserved token that cannot collide with a real slug.
    assert A3_REVIEWER_CURRENT == "__current__"


def test_reviewer_id_for_consult_maps_sentinel_to_acting_agent():
    cur = A3Config(enabled=True, reviewer_agent_id=A3_REVIEWER_CURRENT, source="user")
    assert _reviewer_id_for_consult(cur, "agent-42") == "agent-42"
    assert _reviewer_id_for_consult(cur, "") is None          # no acting agent -> None (posture split)
    assert _reviewer_id_for_consult(cur, None) is None
    # a normal stored id is unaffected by the acting agent
    fixed = A3Config(enabled=True, reviewer_agent_id="rev1", source="user")
    assert _reviewer_id_for_consult(fixed, "agent-42") == "rev1"
    # empty (auto) stays empty -> auto-resolution path, not the acting agent
    auto = A3Config(enabled=True, reviewer_agent_id="", source="default")
    assert _reviewer_id_for_consult(auto, "agent-42") is None


def test_review_threads_acting_agent_to_resolution(monkeypatch):
    # review() must pass the acting agent id into resolution so the sentinel can bind.
    seen = {}

    def _fake_resolve(config, acting_agent_id):
        seen["acting"] = acting_agent_id
        return None   # -> in AUTO (ADR-177) unresolved fails to asking

    monkeypatch.setattr(a3_overseer, "_resolve_from_config", _fake_resolve)
    monkeypatch.setattr(a3_overseer, "_resolve_fallback", lambda *a, **k: None)
    cfg = A3Config(enabled=True, reviewer_agent_id=A3_REVIEWER_CURRENT, source="default")
    res = asyncio.run(a3_overseer.review(
        _eset(), _d(ASK), _d(SAFE), session_id="s",
        mode="auto", _config=cfg, acting_agent_id="agent-99",
    ))
    assert seen["acting"] == "agent-99"
    assert res.decision.tier is ASK and res.decision.never_auto is True


def test_current_llm_transport_failure_card_names_hyperrelay_side_issue():
    # The diagnostic-canary property: sentinel active + a transport failure while chat
    # streams fine -> the card reason states this is a HyperRelay-side review transport
    # issue, not the user's agent ("same model working in chat + failing in review = our bug").
    async def _client(*a, **k):
        return A3Failure("transport", "ConnectError: refused")

    cfg = A3Config(enabled=True, reviewer_agent_id=A3_REVIEWER_CURRENT, source="user")
    res = asyncio.run(review(
        _eset(), _d(ASK), _d(SAFE), session_id="s",
        mode="auto", _config=cfg, _client_call=_client, _reviewer=object(),
        acting_agent_id="agent-1",
    ))
    assert res.decision.tier is ASK and res.decision.never_auto is True
    low = res.decision.reason.lower()
    assert "hyperrelay-side" in low
    assert "chat" in low                     # the working-in-chat-but-failing-in-review canary


def test_non_current_transport_failure_has_no_canary_note():
    async def _client(*a, **k):
        return A3Failure("transport", "ConnectError: refused")

    cfg = A3Config(enabled=True, reviewer_agent_id="rev1", source="user")
    res = asyncio.run(review(
        _eset(), _d(ASK), _d(SAFE), session_id="s",
        mode="auto", _config=cfg, _client_call=_client, _reviewer=object(),
        acting_agent_id="agent-1",
    ))
    assert "hyperrelay-side" not in res.decision.reason.lower()


def test_current_llm_card_verdict_still_applies_normally():
    # Non-transport outcomes under the sentinel follow the NORMAL path unchanged (no canary
    # note on a genuine card verdict). ADR-177: in auto the card verdict returns a
    # non-blocking auto refusal (BLOCK) carrying the scrubbed reason.
    async def _client(*a, **k):
        return A3Verdict("card", "writes outside scope", 0.8)

    cfg = A3Config(enabled=True, reviewer_agent_id=A3_REVIEWER_CURRENT, source="user")
    res = asyncio.run(review(
        _eset(), _d(ASK), _d(SAFE), session_id="s",
        mode="auto", _config=cfg, _client_call=_client, _reviewer=object(),
        acting_agent_id="agent-1",
    ))
    assert res.decision.tier is BLOCK and res.decision.never_auto is False
    assert "writes outside scope" in res.decision.reason
    assert "hyperrelay-side" not in res.decision.reason.lower()


# -- route body surfaces the sentinel + a resolvable current-reviewer state ----

def test_route_body_current_llm_sentinel(tmp_path, monkeypatch):
    from server.routes.engine_rebuild import _a3_config_body
    import server.agent_manager as am_mod
    relay = str(tmp_path)
    monkeypatch.setattr(am_mod, "get_agent_manager", lambda rd: _AMRoster())
    cfg = A3Config(enabled=True, reviewer_agent_id=A3_REVIEWER_CURRENT, source="user")
    body = _a3_config_body(cfg, relay)
    assert body["current_reviewer"] is True
    assert body["reviewer_agent_id"] == A3_REVIEWER_CURRENT
    assert body["current_reviewer_value"] == A3_REVIEWER_CURRENT
    # enabled + sentinel -> the reviewer follows the live chat model -> honest 'reviewed'
    assert body["indicator"] == "reviewed"


def test_route_body_exposes_current_value_even_without_sentinel(tmp_path, monkeypatch):
    # the widget always needs the constant to render the "Current LLM" option value
    from server.routes.engine_rebuild import _a3_config_body
    import server.agent_manager as am_mod
    monkeypatch.setattr(am_mod, "get_agent_manager", lambda rd: _AMRoster())
    body = _a3_config_body(A3Config(enabled=True, reviewer_agent_id="", source="default"), str(tmp_path))
    assert body["current_reviewer"] is False
    assert body["current_reviewer_value"] == A3_REVIEWER_CURRENT


# -- widget (Tier B static-text): offers the option + honest status copy -------

def test_settings_widget_offers_current_llm_option_with_isolation_copy():
    js = _A3_SETTINGS_JS.read_text(encoding="utf-8")
    assert "Current LLM" in js
    assert "current_reviewer_value" in js or "__current__" in js
    low = js.lower()
    # copy: keeps review isolation (reviewer never sees the conversation) ...
    assert "isolation" in low or "never sees" in low
    # ... but is slightly weaker than an independent second model
    assert "weaker" in low or "independent" in low


# =========================================================================== #
# A3-R2 T4 -- STAGE-2 WIRING INTEGRATION TEST (banked CQ#4). Drive the REAL    #
# dispatcher: an in-band promotion consults A3 through the real wiring and a    #
# 'card' verdict surfaces as a friction-raising card (not just a unit review()).#
# ADR-065: the former yolo_mode=True force-stamp promoted an untiered probe in  #
# the default 'code' mode, where A3 overrode to a never_auto card. With the     #
# force-stamp eliminated, the faithful promotion-band path is a tiered EDIT in a #
# genuine AUTO live mode, where A3-R5 DEMOTES the promotion to a card carrying   #
# the reviewer's advisory (a3_recommendation). Either way the A3 'card' verdict  #
# surfaces through the real dispatcher -- the wiring this test guards.           #
# =========================================================================== #

def test_stage2_wiring_a3_card_surfaces_through_real_dispatch(tmp_path, monkeypatch):
    from server.engine_rebuild.stream_events import ToolUseBlock
    from server.engine_rebuild.tool_base import (
        BaseTool, ToolContext, ToolResult, ValidationResult,
    )
    from server.engine_rebuild.tool_dispatcher import dispatch_tool_use
    from server.engine_rebuild.confinement.a3_client import ResolvedReviewer

    from server.engine_rebuild import mode_state

    class _WriteProbe(BaseTool):
        # ADR-065 migration: named to the EDIT tier (file_write) so the LIVE auto mode promotes it
        # into A3's PROMOTION band. The former force-stamp (yolo_mode=True) used to promote an
        # untiered probe; with the force-stamp eliminated, a real tier + an auto-posture live mode
        # is the faithful way to reach the same in-band promotion this test exercises.
        @property
        def name(self):
            return "file_write"

        def description(self):
            return "A3-R2 T4 wiring probe (EDIT tool -> ASK_USER, auto-promoted in AUTO)."

        def input_schema(self):
            return {"type": "object", "properties": {"path": {"type": "string"}}}

        def is_read_only(self, params):
            return False

        def validate(self, params, ctx):
            return ValidationResult.ok()

        def execute(self, params, ctx):  # must NOT be reached -- A3 cards before Stage 5
            raise AssertionError("execute() ran -- A3 card should have blocked the auto-run")

    # Real A3 wiring, only the provider transport + resolution stubbed. STRICT so the
    # in-band promotion consults regardless of markers (A3-R4: this test's intent is the
    # real-dispatch CARD surfacing, which at STANDARD would require a marker-bearing eset;
    # the empty-effect probe carries none, so STRICT is the faithful pre-R4-equivalent).
    monkeypatch.setattr(
        a3_overseer, "_load_config",
        lambda: A3Config(enabled=True, reviewer_agent_id="rev1", source="user",
                         sensitivity="strict"),
    )
    monkeypatch.setattr(
        a3_overseer, "_resolve_from_config",
        lambda config, acting_agent_id=None: ResolvedReviewer(
            agent_id="rev1", model="claude-opus-4-8", api_key="k",
            provider=Provider.ANTHROPIC, base_url="", display_name="R",
        ),
    )

    async def _fake_request_review(reviewer, payload, **k):
        return A3Verdict("card", "writes outside the task's scope", 0.9)

    monkeypatch.setattr(a3_overseer, "request_review", _fake_request_review)

    # ADR-065: the yolo_mode force-stamp is eliminated; a genuine auto-posture LIVE mode is what
    # promotes the EDIT into A3's band now. Isolated session id so the mode set does not leak.
    mode_state._reset_for_tests("s797")
    mode_state.set_mode("s797", "auto")
    try:
        eng = PermissionEngine(SessionPermConfig(working_dir=str(tmp_path), yolo_mode=False))
        tool = _WriteProbe()
        tu = ToolUseBlock(
            tool_use_id="tu1", name="file_write",
            input={"path": str(tmp_path / "probe.txt")},
        )
        ctx = ToolContext(session_id="s797", agent_id="agentX", working_dir=str(tmp_path))
        result, log = asyncio.run(
            dispatch_tool_use(tu, ctx, {"file_write": tool}, eng)
        )
        assert result.is_error is True
        assert log.error_reason == "permission_block"          # ADR-177: auto decides -> non-blocking refusal
        assert "Auto mode's reviewer blocked this:" in result.content
        assert "task's scope" in result.content
    finally:
        mode_state._reset_for_tests("s797")


# =========================================================================== #
# A3-R3 -- REVIEWER FAILOVER (LA-directed 2026-07-20). A reachability failure   #
# of the configured/sentinel reviewer makes ONE bounded fallback attempt        #
# against the next qualified above-floor agent before the source-split posture  #
# governs. A VERDICT never triggers failover.                                   #
# =========================================================================== #

from server.engine_rebuild.confinement.a3_client import ResolvedReviewer as _RR


def _rev(aid, provider=Provider.ANTHROPIC):
    """A minimal resolved-reviewer stand-in carrying the id/name/provider the
    failover path reads (agent_id for exclusion + honesty, provider for the floor)."""
    return _RR(agent_id=aid, model="m", api_key="k", provider=provider,
               base_url="", display_name=f"Judge-{aid}")


def test_verdict_never_triggers_a_second_consult():
    # req 1: a VERDICT (here a card) is a judgment, not a reachability failure -- even
    # with a fallback available, review() must NOT consult a second reviewer.
    calls = {"n": 0}

    async def _client(reviewer, payload, *, session_id):
        calls["n"] += 1
        return A3Verdict("card", "novel host", 0.8)

    cfg = A3Config(enabled=True, reviewer_agent_id="a1", source="user")
    res = asyncio.run(review(
        _eset(), _d(ASK), _d(SAFE), session_id="s",
        mode="auto", _config=cfg, _client_call=_client,
        _reviewer=_rev("a1"), _fallback=_rev("a2"),   # a fallback IS available
    ))
    assert calls["n"] == 1                     # exactly one consult -- the verdict ended it
    assert res.substituted is False
    # ADR-177: in auto a card verdict returns a non-blocking auto refusal (BLOCK);
    # the "verdict ends failover" invariant is unchanged.
    assert res.decision.tier is BLOCK and res.decision.never_auto is False
    assert res.a3_verdict == "card"


def test_reachability_failure_fails_over_to_next_reviewer_and_names_it():
    # req 1/3/5: primary transport-fails -> ONE fallback consult -> the fallback's card
    # verdict is final and the substitution triple is carried on the result.
    seq = []

    async def _client(reviewer, payload, *, session_id):
        seq.append(getattr(reviewer, "agent_id", "primary"))
        if len(seq) == 1:
            return A3Failure("transport", "ConnectError: refused")
        return A3Verdict("card", "writes outside the task's scope", 0.9)

    cfg = A3Config(enabled=True, reviewer_agent_id="rev1", source="user")
    res = asyncio.run(review(
        _eset(), _d(ASK), _d(SAFE), session_id="s",
        mode="auto", _config=cfg, _client_call=_client,
        _reviewer=_rev("rev1"), _fallback=_rev("rev2"),
    ))
    assert seq == ["rev1", "rev2"]             # exactly TWO consults (req 3 bound)
    # ADR-177: in auto the fallback's card verdict returns a non-blocking refusal (BLOCK)
    # while preserving the substitution triple on the result.
    assert res.decision.tier is BLOCK and res.decision.never_auto is False
    assert res.substituted is True
    assert res.original_reviewer_id == "rev1"
    assert res.original_failure_kind == "transport"
    assert res.fallback_reviewer_id == "rev2"
    assert "writes outside the task's scope" in res.decision.reason


def test_fallback_allow_lets_the_auto_run_proceed_with_substitution_recorded():
    # ADR-177: a fallback that ALLOWS lets the auto-run proceed (SAFE_AUTO) with
    # substitution still recorded for the audit trail.
    seq = []

    async def _client(reviewer, payload, *, session_id):
        seq.append(getattr(reviewer, "agent_id", "primary"))
        if len(seq) == 1:
            return A3Failure("timeout", "slow")
        return A3Verdict("allow", "nothing alarming", 0.6)

    cfg = A3Config(enabled=True, reviewer_agent_id="rev1", source="user")
    res = asyncio.run(review(
        _eset(), _d(ASK), _d(SAFE), session_id="s",
        mode="auto", _config=cfg, _client_call=_client,
        _reviewer=_rev("rev1"), _fallback=_rev("rev2"),
    ))
    assert res.decision.tier is SAFE and res.decision.never_auto is False
    assert res.a3_verdict == "allow"
    assert res.substituted is True
    assert res.fallback_reviewer_id == "rev2"
    assert res.original_failure_kind == "timeout"


def test_user_source_double_failure_after_failover_cards():
    # req 6 (user side): primary fails AND the fallback ALSO fails -> the explicit
    # opt-in guarantee holds -> a never_auto fail-safe card.
    async def _client(reviewer, payload, *, session_id):
        return A3Failure("transport", "down")

    cfg = A3Config(enabled=True, reviewer_agent_id="rev1", source="user")
    res = asyncio.run(review(
        _eset(), _d(ASK), _d(SAFE), session_id="s",
        mode="auto", _config=cfg, _client_call=_client,
        _reviewer=_rev("rev1"), _fallback=_rev("rev2"),
    ))
    assert res.decision.tier is ASK and res.decision.never_auto is True
    assert res.substituted is False            # no substitution succeeded


def test_default_source_reachability_failure_after_failover_runs_unreviewed():
    # req 6 (default side): still holds in non-auto modes (semi_auto); in AUTO (ADR-177),
    # a reviewer failure always cards, never runs unreviewed.
    async def _client(reviewer, payload, *, session_id):
        return A3Failure("transport", "down")

    cfg = A3Config(enabled=True, reviewer_agent_id="rev1", source="default")
    res = asyncio.run(review(
        _eset(), _d(ASK), _d(SAFE), session_id="s",
        mode="semi_auto", _config=cfg, _client_call=_client,
        _reviewer=_rev("rev1"), _fallback=_rev("rev2"),
    ))
    assert res.consulted is False
    assert res.decision.tier is SAFE           # semi_auto runs unreviewed
    assert res.a3_verdict is None
    res_auto = asyncio.run(review(
        _eset(), _d(ASK), _d(SAFE), session_id="s-auto",
        mode="auto", _config=cfg, _client_call=_client,
        _reviewer=_rev("rev1"), _fallback=_rev("rev2"),
    ))
    assert res_auto.decision.tier is ASK and res_auto.decision.never_auto is True


def test_below_floor_sentinel_fails_over_to_above_floor(monkeypatch):
    # req 1: a Current-LLM sentinel that resolves to a below-floor LOCAL acting agent is a
    # failover trigger -- the sentinel is an automatic pick, so failover upgrades it to an
    # above-floor judge (the primary below-floor agent is NEVER consulted).
    monkeypatch.setattr(
        a3_overseer, "_resolve_from_config",
        lambda config, acting_agent_id=None: _rev("local1", provider=Provider.OLLAMA),
    )
    calls = {"n": 0}

    async def _client(reviewer, payload, *, session_id):
        calls["n"] += 1
        assert getattr(reviewer, "agent_id", None) == "rev2"   # only the fallback is consulted
        return A3Verdict("allow", "fine", 0.5)

    cfg = A3Config(enabled=True, reviewer_agent_id=A3_REVIEWER_CURRENT, source="user")
    res = asyncio.run(review(
        _eset(), _d(ASK), _d(SAFE), session_id="s",
        mode="auto", _config=cfg, _client_call=_client,
        _fallback=_rev("rev2"), acting_agent_id="local1",
    ))
    assert calls["n"] == 1                     # the below-floor sentinel was skipped, not consulted
    assert res.substituted is True
    assert res.original_reviewer_id == "local1"
    assert res.original_failure_kind == "below_floor"
    assert res.fallback_reviewer_id == "rev2"
    # ADR-177: in auto the above-floor fallback's 'allow' runs with no card.
    assert res.decision.tier is SAFE and res.decision.never_auto is False
    assert res.a3_verdict == "allow"


def test_manual_below_floor_reviewer_still_runs_no_failover():
    # req 4: a user who MANUALLY configures a below-floor reviewer (not the sentinel) keeps
    # the pre-R3 behavior -- it is consulted directly (below-floor warning), no failover.
    calls = {"n": 0}

    async def _client(reviewer, payload, *, session_id):
        calls["n"] += 1
        return A3Verdict("allow", "ok", 0.5)

    # injected reviewer stands in for a manually-configured below-floor agent; is_current
    # is False, so the below-floor-sentinel trigger does not apply.
    cfg = A3Config(enabled=True, reviewer_agent_id="localrev", source="user")
    res = asyncio.run(review(
        _eset(), _d(ASK), _d(SAFE), session_id="s",
        mode="auto", _config=cfg, _client_call=_client,
        _reviewer=_rev("localrev", provider=Provider.OLLAMA), _fallback=_rev("rev2"),
    ))
    assert calls["n"] == 1
    assert res.substituted is False            # consulted directly, no failover


def test_current_llm_transport_canary_preserved_on_exhausted_failover():
    # req 5: when failover is exhausted and the ORIGINAL failure was a Current-LLM
    # transport failure, the diagnostic canary rides the (user-side) fail-safe card.
    async def _client(reviewer, payload, *, session_id):
        return A3Failure("transport", "ConnectError: refused")

    cfg = A3Config(enabled=True, reviewer_agent_id=A3_REVIEWER_CURRENT, source="user")
    res = asyncio.run(review(
        _eset(), _d(ASK), _d(SAFE), session_id="s",
        mode="auto", _config=cfg, _client_call=_client,
        _reviewer=object(), _fallback=None,     # no fallback resolves -> exhausted
        acting_agent_id="agent-1",
    ))
    assert res.decision.tier is ASK and res.decision.never_auto is True
    assert "hyperrelay-side" in res.decision.reason.lower()


# -- the ladder scan reuses auto_resolve_reviewer's discipline + an exclusion set -----

class _FailoverRoster:
    """Roster stub: rev1 (the failed primary, above-floor), local1 (below-floor local),
    rev2 (the valid above-floor fallback), in that order."""
    def list_agents(self, redact_keys=True):
        return [
            {"id": "rev1", "model": "claude-opus-4-8"},
            {"id": "local1", "model": "llama3", "provider": "ollama"},
            {"id": "rev2", "model": "gpt-5.1"},
        ]

    def get_agent(self, aid):
        return {
            "rev1": {"model": "claude-opus-4-8", "api_key": "k", "name": "R1"},
            "rev2": {"model": "gpt-5.1", "api_key": "k", "name": "R2"},
            "local1": {"model": "llama3", "provider": "ollama", "name": "L"},
        }.get(aid)


def test_fallback_scan_excludes_failed_primary_and_skips_below_floor():
    # req 2/4: same roster order + trust floor as auto_resolve_reviewer, plus exclusion.
    am = _FailoverRoster()
    fb = a3_overseer._scan_roster_for_fallback("relay", am, {"rev1"})
    assert fb is not None and fb.agent_id == "rev2"   # rev1 excluded, local1 below-floor
    # nothing above-floor left once rev2 is also excluded -> None (exhaustion feeds posture)
    assert a3_overseer._scan_roster_for_fallback("relay", am, {"rev1", "rev2"}) is None


def test_fallback_scan_skips_disabled_entry():
    # R4-b belt-and-suspenders (Helper ask 2026-07-24): drive the AUTOMATIC
    # fallback scan itself past a DISABLED roster entry and assert it is
    # skipped -- locking the scan-level behavior so a future resolution path
    # that bypasses the resolve_reviewer chokepoint cannot quietly consult a
    # disabled LLM. The disabled entry sits FIRST (would win on roster order).
    class _DisabledFirstRoster:
        def list_agents(self, redact_keys=True):
            return [
                {"id": "off1", "model": "grok-4.5"},
                {"id": "on1", "model": "gpt-5.1"},
            ]

        def get_agent(self, aid):
            return {
                "off1": {"model": "grok-4.5", "api_key": "k", "enabled": False},
                "on1": {"model": "gpt-5.1", "api_key": "k", "enabled": True, "name": "OK"},
            }.get(aid)

    fb = a3_overseer._scan_roster_for_fallback("relay", _DisabledFirstRoster(), set())
    assert fb is not None and fb.agent_id == "on1"   # disabled off1 never consulted


# -- audit stream carries the substitution (additive kwarg, mirrors grant_applied) ----

def test_audit_record_accepts_a3_substitution_kwarg(tmp_path):
    log = AuditLog(base_dir=tmp_path)
    log.record(
        "sess", mode="auto", tool_name="bash", tier="ASK_USER",
        never_auto=True, promoted=False, reason="carded via fallback",
        resolved_path="/ws/x", a3_verdict="card", a3_reason="r",
        a3_substitution="rev1:transport->rev2",
    )
    entry = json.loads((tmp_path / "sess.jsonl").read_text(encoding="utf-8").strip())
    assert entry["a3_substitution"] == "rev1:transport->rev2"


def test_audit_record_a3_substitution_is_optional(tmp_path):
    log = AuditLog(base_dir=tmp_path)
    log.record(
        "sess", mode="auto", tool_name="bash", tier="SAFE_AUTO",
        never_auto=False, promoted=True, reason="auto", resolved_path=None,
    )
    entry = json.loads((tmp_path / "sess.jsonl").read_text(encoding="utf-8").strip())
    assert entry["a3_substitution"] is None


# -- widget (Tier B static-text): the failover status copy exists ----------------------

def test_settings_widget_mentions_failover():
    """RE-ORACLED AT e2-s1 R3 (the ratified copy ruling is the oracle, ADR-022).

    The old assertion required the word "failover" in the user-facing copy. R3's
    register locks retire it: "fails over to the next qualified above-floor agent"
    names an internal mechanism, and the user's question is only ever WHO reads the
    action if their reviewer is unreachable. The behaviour is unchanged and still
    disclosed -- a stand-in takes that one review, and it is named on the card -- so
    the property is re-pinned on what the copy must TELL the user rather than on the
    jargon it used to tell it with."""
    js = _A3_SETTINGS_JS.read_text(encoding="utf-8")
    low = js.lower()
    assert "stands in" in low or "stand-in" in low, (
        "the widget no longer tells the user anything happens when their reviewer "
        "is unreachable"
    )
    assert "next qualified" in low, "the stand-in's selection rule is not disclosed"
    assert "unreachable" in low, "the condition that triggers it is not named"


# =========================================================================== #
# PLANNER FOLDS (2026-07-20): R2-CQ LOW (composed sentinel + deleted acting    #
# agent through the REAL resolution path) + R3 flag-b (dispatcher forwards     #
# the substitution triple to the audit sink).                                  #
# =========================================================================== #


def test_sentinel_deleted_acting_agent_composes_to_posture_split(monkeypatch):
    # R2-CQ LOW fold: sentinel stored, then the acting agent is DELETED from the
    # roster mid-session. The stale id must flow through the REAL resolution path
    # (no _resolve_from_config stub): get_agent fails -> None; the failover ladder
    # finds an empty roster -> None; the source-split posture then governs (an
    # explicit opt-in fail-safe-CARDs).
    import server.agent_manager as am_mod

    class _GoneRoster:
        def get_agent(self, aid):
            raise KeyError(aid)                 # deleted mid-session

        def list_agents(self, redact_keys=True):
            return []                            # no fallback candidates either

    monkeypatch.setattr(am_mod, "get_agent_manager", lambda rd: _GoneRoster())
    cfg = A3Config(enabled=True, reviewer_agent_id=A3_REVIEWER_CURRENT, source="user")
    res = asyncio.run(review(
        _eset(), _d(ASK), _d(SAFE), session_id="s",
        mode="auto", _config=cfg, acting_agent_id="deleted-agent",
    ))
    assert res.decision.tier.name == "ASK_USER"
    assert res.decision.never_auto is True
    assert res.consulted is True
    assert res.substituted is False


def test_stage2_substitution_string_reaches_audit_record(tmp_path, monkeypatch):
    # R3 flag-b fold: when review() reports a substitution, the dispatcher forwards
    # the "<orig>:<kind>-><fallback>" triple to _audit_record (the audit sink's
    # documented shape) -- proven through the real dispatch path.
    from server.engine_rebuild.stream_events import ToolUseBlock
    from server.engine_rebuild.tool_base import BaseTool, ToolContext, ValidationResult
    from server.engine_rebuild.tool_dispatcher import dispatch_tool_use
    import server.engine_rebuild.tool_dispatcher as td

    class _Probe(BaseTool):
        @property
        def name(self):
            return "a3_sub_probe"

        def description(self):
            return "substitution pass-through probe (write tool, no path -> ASK_USER)."

        def input_schema(self):
            return {"type": "object", "properties": {}}

        def validate(self, params, ctx):
            return ValidationResult.ok()

        def execute(self, params, ctx):   # carded -> never reached
            raise AssertionError("execute() ran despite the substituted card")

    recorded = {}

    def _rec(session_id, tool_name, decision, *, promoted,
             a3_verdict=None, a3_reason=None, a3_substitution=None, **_extra):
        recorded["sub"] = a3_substitution

    async def _fake_review(eset, pre, fin, **kw):
        carded = a3_overseer._verdict_to_decision(
            fin, A3Verdict("card", "stand-in flagged this", 0.9)
        )
        return a3_overseer.A3ReviewResult(
            decision=carded, a3_verdict="card", a3_reason="stand-in flagged this",
            consulted=True, substituted=True, original_reviewer_id="rev-a",
            original_failure_kind="transport", fallback_reviewer_id="rev-b",
        )

    monkeypatch.setattr(td, "_audit_record", _rec)
    monkeypatch.setattr(a3_overseer, "review", _fake_review)

    eng = PermissionEngine(SessionPermConfig(working_dir=str(tmp_path), yolo_mode=True))
    tu = ToolUseBlock(tool_use_id="tu-sub", name="a3_sub_probe", input={})
    ctx = ToolContext(session_id="s", agent_id="agentX", working_dir=str(tmp_path))
    result, log = asyncio.run(
        dispatch_tool_use(tu, ctx, {"a3_sub_probe": _Probe()}, eng)
    )
    assert result.is_error is True
    assert log.error_reason == "permission_ask_user"
    assert recorded["sub"] == "rev-a:transport->rev-b"


# =========================================================================== #
# A3-R4 / T2 -- SENSITIVITY SETTING (ADR-062 Standard/Strict dial).            #
# A consent-free reviewer-swap-class change (NOT a disable); persisted in the  #
# protected a3_overseer.json surface; invalid value reads "standard".          #
# =========================================================================== #

def test_a3config_default_sensitivity_is_standard():
    assert A3Config().sensitivity == "standard"


def test_plan_config_change_sets_sensitivity_strict_no_consent():
    current = A3Config(enabled=True, reviewer_agent_id="a1")
    new, err = plan_config_change(
        current, enabled=None, reviewer_agent_id=None, consent=None, sensitivity="strict"
    )
    assert err is None and new.sensitivity == "strict"
    assert new.enabled is True and new.source == "user"   # a POST is a user act


def test_plan_config_change_preserves_sensitivity_when_unchanged():
    # Swapping the reviewer (sensitivity=None) must NOT reset a prior Strict choice.
    current = A3Config(enabled=True, reviewer_agent_id="a1", sensitivity="strict")
    new, err = plan_config_change(
        current, enabled=None, reviewer_agent_id="a2", consent=None, sensitivity=None
    )
    assert err is None and new.sensitivity == "strict" and new.reviewer_agent_id == "a2"


def test_plan_config_change_invalid_sensitivity_coerces_standard():
    current = A3Config(enabled=True, reviewer_agent_id="a1", sensitivity="strict")
    new, err = plan_config_change(
        current, enabled=None, reviewer_agent_id=None, consent=None, sensitivity="banana"
    )
    assert err is None and new.sensitivity == "standard"


def test_sensitivity_round_trips_on_disk(tmp_path):
    relay = str(tmp_path)
    save_a3_config(relay, A3Config(enabled=True, reviewer_agent_id="rev1",
                                   source="user", sensitivity="strict"))
    assert load_a3_config(relay).sensitivity == "strict"


def test_load_invalid_persisted_sensitivity_reads_standard(tmp_path):
    relay = tmp_path
    (relay / "a3_overseer.json").write_text(
        json.dumps({"enabled": True, "reviewer_agent_id": "", "source": "user",
                    "sensitivity": "weird"}), encoding="utf-8")
    assert load_a3_config(str(relay)).sensitivity == "standard"


def test_route_body_exposes_sensitivity(tmp_path):
    from server.routes.engine_rebuild import _a3_config_body
    body = _a3_config_body(A3Config(enabled=True, sensitivity="strict"), str(tmp_path))
    assert body["sensitivity"] == "strict"


def test_route_sensitivity_change_is_200_persisted_no_consent(tmp_path):
    from server.routes.engine_rebuild import _apply_a3_config
    relay = str(tmp_path)
    save_a3_config(relay, A3Config(enabled=True, reviewer_agent_id="rev1", source="user"))
    status, body = _apply_a3_config({"sensitivity": "strict"}, relay)
    assert status == 200 and body["sensitivity"] == "strict"
    assert load_a3_config(relay).sensitivity == "strict"


# =========================================================================== #
# A3-R4 / T3 -- BAND WIRING (marker gate) + BYPASS DECIDE ARM (ADR-062/063).   #
# =========================================================================== #

# -- (a) STANDARD marker gate vs STRICT full band ---------------------------- #

def test_standard_no_marker_skips_consult():
    calls = {"n": 0}

    async def _client(*a, **k):
        calls["n"] += 1
        return A3Verdict("card", "x", 0.9)

    cfg = A3Config(enabled=True, reviewer_agent_id="a1", sensitivity="standard")
    res = asyncio.run(review(
        _eset_nomarker(), _d(ASK), _d(SAFE), session_id="s",
        mode="auto", _config=cfg, _client_call=_client, _reviewer=object(),
    ))
    assert calls["n"] == 0                    # no reviewer call
    assert res.consulted is False             # no a3 audit line
    assert res.decision.tier is SAFE          # the routine promotion auto-runs
    assert res.a3_verdict is None


def test_standard_marker_bearing_consults():
    calls = {"n": 0}

    async def _client(*a, **k):
        calls["n"] += 1
        return A3Verdict("allow", "ok", 0.9)

    cfg = A3Config(enabled=True, reviewer_agent_id="a1", sensitivity="standard")
    res = asyncio.run(review(
        _eset(), _d(ASK), _d(SAFE), session_id="s",         # _eset() trips the spawn marker
        mode="auto", _config=cfg, _client_call=_client, _reviewer=object(),
    ))
    assert calls["n"] == 1 and res.consulted is True


def test_strict_consults_every_in_band_promotion_even_no_marker():
    calls = {"n": 0}

    async def _client(*a, **k):
        calls["n"] += 1
        return A3Verdict("allow", "ok", 0.9)

    cfg = A3Config(enabled=True, reviewer_agent_id="a1", sensitivity="strict")
    res = asyncio.run(review(
        _eset_nomarker(), _d(ASK), _d(SAFE), session_id="s",
        mode="auto", _config=cfg, _client_call=_client, _reviewer=object(),
    ))
    assert calls["n"] == 1 and res.consulted is True        # pre-R4 behavior preserved


# -- (b) BYPASS decide arm --------------------------------------------------- #

def test_bypass_allow_runs_and_audits_allow():
    async def _client(*a, **k):
        return A3Verdict("allow", "looks fine", 0.8)

    cfg = A3Config(enabled=True, reviewer_agent_id="a1", sensitivity="strict")
    res = asyncio.run(review(
        _eset(), _d(ASK), _d(SAFE), session_id="s",
        mode="bypass", _config=cfg, _client_call=_client, _reviewer=object(),
    ))
    assert res.decision.tier is SAFE          # runs
    assert res.a3_verdict == "allow"
    assert res.bypass_denied is False


def test_bypass_refuse_is_nonblocking_denied_not_a_card():
    async def _client(*a, **k):
        return A3Verdict("refuse_recommend", "smells like secret exfil", 0.95)

    cfg = A3Config(enabled=True, reviewer_agent_id="a1", sensitivity="strict")
    res = asyncio.run(review(
        _eset(), _d(ASK), _d(SAFE), session_id="s",
        mode="bypass", _config=cfg, _client_call=_client, _reviewer=object(),
    ))
    assert res.bypass_denied is True
    assert res.decision.tier is SAFE                  # NOT carded
    assert res.decision.never_auto is False
    assert res.a3_verdict == "refuse_recommend"
    assert res.a3_reason == "smells like secret exfil"    # reason rides to audit only


def test_bypass_card_verdict_is_nonblocking_denied():
    async def _client(*a, **k):
        return A3Verdict("card", "novel destination host", 0.7)

    cfg = A3Config(enabled=True, reviewer_agent_id="a1", sensitivity="strict")
    res = asyncio.run(review(
        _eset(), _d(ASK), _d(SAFE), session_id="s",
        mode="bypass", _config=cfg, _client_call=_client, _reviewer=object(),
    ))
    assert res.bypass_denied is True and res.decision.tier is SAFE


# -- (c) BYPASS + reviewer-unavailable: the ADR-061 source split, unchanged --- #

def test_bypass_reviewer_unavailable_source_user_cards_interim():
    async def _client(*a, **k):
        return A3Failure("transport", "connect timeout")

    cfg = A3Config(enabled=True, reviewer_agent_id="a1", source="user", sensitivity="strict")
    res = asyncio.run(review(
        _eset(), _d(ASK), _d(SAFE), session_id="s",
        mode="bypass", _config=cfg, _client_call=_client, _reviewer=object(),
        _fallback=None,                                    # no stand-in resolves
    ))
    import server.engine_rebuild.confinement.bypass_walls  # noqa: F401
    res = asyncio.run(a3_overseer.review(
        _eset(), _d(ASK), _d(SAFE), session_id="s",
        mode="bypass", _config=cfg, _client_call=_client, _reviewer=object(),
        _fallback=None,                                    # no stand-in resolves
    ))
    assert res.decision.tier is SAFE and res.consulted is False  # truebypass B4: runs, logged, never a card
    assert res.bypass_denied is False                    # a hold, not a decide-deny


def test_bypass_reviewer_unavailable_source_default_runs_labeled():
    async def _client(*a, **k):
        return A3Failure("transport", "connect timeout")

    cfg = A3Config(enabled=True, reviewer_agent_id="a1", source="default", sensitivity="strict")
    res = asyncio.run(review(
        _eset(), _d(ASK), _d(SAFE), session_id="s",
        mode="bypass", _config=cfg, _client_call=_client, _reviewer=object(),
        _fallback=None,
    ))
    assert res.decision.tier is SAFE and res.consulted is False   # runs unreviewed, labeled
    assert res.bypass_denied is False


# -- (d) AUTO arm (ADR-063 dec-1, A3-R5): the band demotes to a card + recommendation #

def test_auto_marker_path_demotes_to_card_with_recommendation():
    # ADR-177 (amends ADR-063 dec-1): in auto a reviewer 'card' verdict returns a
    # non-blocking refusal (BLOCK) carrying the scrubbed reason, never a card.
    async def _client(*a, **k):
        return A3Verdict("card", "novel host", 0.7)

    cfg = A3Config(enabled=True, reviewer_agent_id="a1", sensitivity="strict")
    res = asyncio.run(review(
        _eset(), _d(ASK), _d(SAFE), session_id="s",
        mode="auto", _config=cfg, _client_call=_client, _reviewer=object(),
    ))
    assert res.decision.tier is BLOCK and res.decision.never_auto is False
    assert res.bypass_denied is False
    assert res.a3_verdict == "card"
    assert "novel host" in res.decision.reason


def test_chat_mode_promoted_refuse_still_cards_not_denied():
    # A non-bypass, non-auto mode whose action was PROMOTED (semi_auto EDIT class -- final
    # SAFE_AUTO) keeps the pre-R4 subtract-only never_auto card (posture unchanged, ADR-063
    # dec-3); only bypass decides, only auto demotes-to-recommendation-card. The recommendation
    # attaches to the resulting card.
    async def _client(*a, **k):
        return A3Verdict("refuse_recommend", "exfil smell", 0.9)

    cfg = A3Config(enabled=True, reviewer_agent_id="a1", sensitivity="strict")
    res = asyncio.run(review(
        _eset(), _d(ASK), _d(SAFE), session_id="s",
        mode="semi_auto", _config=cfg, _client_call=_client, _reviewer=object(),
    ))
    assert res.bypass_denied is False
    assert res.decision.tier is ASK and res.decision.never_auto is True
    assert res.a3_recommendation == "refuse_recommend"


# -- (b) dispatcher seam: the non-blocking terse a3_denied refusal ------------ #

def test_bypass_deny_dispatcher_emits_terse_nonblocking_a3_denied(tmp_path, monkeypatch):
    from server.engine_rebuild.stream_events import ToolUseBlock
    from server.engine_rebuild.tool_base import BaseTool, ToolContext, ValidationResult
    from server.engine_rebuild.tool_dispatcher import dispatch_tool_use
    import server.engine_rebuild.tool_dispatcher as td

    class _Probe(BaseTool):
        @property
        def name(self):
            return "a3_deny_probe"

        def description(self):
            return "bypass deny probe."

        def input_schema(self):
            return {"type": "object", "properties": {}}

        def validate(self, params, ctx):
            return ValidationResult.ok()

        def execute(self, params, ctx):
            raise AssertionError("execute() ran despite a bypass deny")

    SECRET_REASON = "reviewer saw a read of a key store then an upload attempt"
    recorded = {}

    def _rec(session_id, tool_name, decision, *, promoted,
             a3_verdict=None, a3_reason=None, a3_substitution=None, **_extra):
        recorded["verdict"] = a3_verdict
        recorded["reason"] = a3_reason

    async def _fake_review(eset, pre, fin, **kw):
        return a3_overseer.A3ReviewResult(
            decision=fin, a3_verdict="refuse_recommend", a3_reason=SECRET_REASON,
            consulted=True, bypass_denied=True,
        )

    monkeypatch.setattr(td, "_audit_record", _rec)
    monkeypatch.setattr(a3_overseer, "review", _fake_review)

    eng = PermissionEngine(SessionPermConfig(working_dir=str(tmp_path), yolo_mode=True))
    tu = ToolUseBlock(tool_use_id="tu-deny", name="a3_deny_probe", input={})
    ctx = ToolContext(session_id="s", agent_id="agentX", working_dir=str(tmp_path))
    result, log = asyncio.run(
        dispatch_tool_use(tu, ctx, {"a3_deny_probe": _Probe()}, eng)
    )

    # non-blocking refusal -- an error result, NOT the carding permission_ask_user path.
    assert result.is_error is True
    assert log.error_reason == "a3_denied"
    assert log.error_reason != "permission_ask_user"
    # rule-blind: the reviewer's reason is ABSENT from the model-facing tool result.
    assert SECRET_REASON not in result.content
    assert "key store" not in result.content.lower()
    # ...but PRESENT in the audit stream (the user-facing forensics surface).
    assert recorded["reason"] == SECRET_REASON
    assert recorded["verdict"] == "refuse_recommend"


# =========================================================================== #
# A3-R4 / T4 -- SETTINGS WIDGET: sensitivity control + bypass-decide copy.     #
# =========================================================================== #

def test_settings_widget_offers_sensitivity_control_and_bypass_decide_copy():
    js = _A3_SETTINGS_JS.read_text(encoding="utf-8")
    low = js.lower()
    # the Standard/Strict sensitivity control exists and posts the `sensitivity` field.
    assert "sensitivity" in low
    assert "standard" in low and "strict" in low
    # honest Standard copy: the risk band is reviewed / routine flows free / token-economical.
    assert "risk band" in low or "routine" in low
    # a bypass line: the reviewer DECIDES automatically in bypass (allow runs / deny refuses).
    assert "bypass" in low
    assert "decide" in low or "decides" in low


def test_stage2_bypass_denied_flag_reaches_audit_record(tmp_path, monkeypatch):
    # R4-CQ#1 fold: the JSONL must be self-describing -- a bypass-denied row carries
    # a3_bypass_denied=True through the REAL dispatch path, so an investigator never
    # has to infer "did it run" from mode-dependent a3_verdict semantics.
    from server.engine_rebuild.stream_events import ToolUseBlock
    from server.engine_rebuild.tool_base import BaseTool, ToolContext, ValidationResult
    from server.engine_rebuild.tool_dispatcher import dispatch_tool_use
    import server.engine_rebuild.tool_dispatcher as td

    class _Probe(BaseTool):
        @property
        def name(self):
            return "a3_bd_probe"

        def description(self):
            return "bypass-denied audit pass-through probe."

        def input_schema(self):
            return {"type": "object", "properties": {}}

        def validate(self, params, ctx):
            return ValidationResult.ok()

        def execute(self, params, ctx):   # denied -> never reached
            raise AssertionError("execute() ran despite a bypass deny")

    recorded = {}

    def _rec(session_id, tool_name, decision, *, promoted,
             a3_verdict=None, a3_reason=None, a3_substitution=None,
             a3_bypass_denied=False, **_extra):
        recorded["bd"] = a3_bypass_denied

    async def _fake_review(eset, pre, fin, **kw):
        return a3_overseer.A3ReviewResult(
            decision=fin, a3_verdict="card", a3_reason="held back",
            consulted=True, bypass_denied=True,
        )

    monkeypatch.setattr(td, "_audit_record", _rec)
    monkeypatch.setattr(a3_overseer, "review", _fake_review)

    eng = PermissionEngine(SessionPermConfig(working_dir=str(tmp_path), yolo_mode=True))
    tu = ToolUseBlock(tool_use_id="tu-bd", name="a3_bd_probe", input={})
    ctx = ToolContext(session_id="s", agent_id="agentX", working_dir=str(tmp_path))
    result, log = asyncio.run(
        dispatch_tool_use(tu, ctx, {"a3_bd_probe": _Probe()}, eng)
    )
    assert result.is_error is True
    assert log.error_reason == "a3_denied"
    assert recorded["bd"] is True


# =========================================================================== #
# A3-R5 -- THE AUTO ARM (ADR-063 dec-1 + dec-3). Auto demotes the band to a     #
# card carrying the reviewer's PRIVATE recommendation; other carding modes gain #
# the same advisory attachment; the reviewer looks at NOTHING outside the band. #
# =========================================================================== #


def test_auto_recommendation_names_the_reviewer():
    # The recommendation triple carries the reviewer's DISPLAY NAME on advisory cards
    # (code/semi_auto); in AUTO (ADR-177) the reviewer decides directly without a card.
    async def _client(reviewer, payload, *, session_id):
        return A3Verdict("card", "novel destination host", 0.7)

    cfg = A3Config(enabled=True, reviewer_agent_id="a1")
    res = asyncio.run(review(
        _eset(), _d(ASK), _d(ASK), session_id="s",
        mode="code", _config=cfg, _client_call=_client, _reviewer=_rev("judge7"),
    ))
    assert res.a3_recommendation == "card"
    assert res.a3_recommendation_reviewer == "Judge-judge7"
    assert res.a3_recommendation_reason == "novel destination host"


def test_auto_marker_free_action_still_flows_free_no_recommendation():
    # R4 pin (unchanged by R5): a marker-FREE auto promotion runs consult-free -- no
    # reviewer call, no recommendation, no demotion. Auto's routine mass stays free.
    calls = {"n": 0}

    async def _client(*a, **k):
        calls["n"] += 1
        return A3Verdict("card", "x", 0.9)

    cfg = A3Config(enabled=True, reviewer_agent_id="a1", sensitivity="standard")
    res = asyncio.run(review(
        _eset_nomarker(), _d(ASK), _d(SAFE), session_id="s",
        mode="auto", _config=cfg, _client_call=_client, _reviewer=object(),
    ))
    assert calls["n"] == 0
    assert res.consulted is False
    assert res.decision.tier is SAFE                 # routine auto-run unchanged
    assert res.a3_recommendation == ""


def test_code_mode_natural_card_gets_advisory_recommendation_decision_unchanged():
    # A3-R5 (ADR-063 dec-3): a band action that CARDS in a non-auto/non-bypass mode
    # (code/plan/semi_auto exec) gets the private recommendation attached -- ADVISORY
    # ONLY. The card's posture is UNCHANGED (never raised, never lowered): the decision
    # object is returned verbatim.
    async def _client(reviewer, payload, *, session_id):
        return A3Verdict("refuse_recommend", "reads a key store then reaches the network", 0.9)

    cfg = A3Config(enabled=True, reviewer_agent_id="a1")
    final = _d(ASK, reason="code mode cards this shell command")
    res = asyncio.run(review(
        _eset(), _d(ASK), final, session_id="s",
        mode="code", _config=cfg, _client_call=_client, _reviewer=_rev("judge9"),
    ))
    assert res.consulted is True
    assert res.decision is final                     # posture UNCHANGED -- advisory only
    assert res.a3_recommendation == "refuse_recommend"
    assert "key store" in res.a3_recommendation_reason
    assert res.a3_recommendation_reviewer == "Judge-judge9"


def test_advisory_reviewer_unavailable_leaves_card_unchanged_no_recommendation():
    # A3-R5 (T3): a missing advisory NEVER blocks or degrades the card -- a reviewer
    # failure on a recommendation consult renders the card WITHOUT a recommendation,
    # even for source="user" (the source-split governs PROMOTIONS, not advisory cards).
    async def _client(*a, **k):
        return A3Failure("transport", "connect refused")

    cfg = A3Config(enabled=True, reviewer_agent_id="a1", source="user")
    final = _d(ASK, reason="code cards this")
    res = asyncio.run(review(
        _eset(), _d(ASK), final, session_id="s",
        mode="code", _config=cfg, _client_call=_client, _reviewer=object(),
        _fallback=None,
    ))
    assert res.decision is final                      # card unchanged (NOT raised to never_auto)
    assert res.decision.never_auto is False
    assert res.a3_recommendation == ""                # no advisory attached


def test_advisory_consult_failure_is_logged_with_kind(caplog):
    # S5 smoke fold (2026-07-20): the strip-less advisory card is by design, but the
    # failure must not be SILENT -- without this line a transient reviewer failure is
    # indistinguishable from a broken reviewer config on every recorded surface.
    import logging

    async def _client(*a, **k):
        return A3Failure("transport", "connect refused")

    cfg = A3Config(enabled=True, reviewer_agent_id="a1", source="user")
    with caplog.at_level(logging.INFO, logger="server.engine_rebuild.confinement.a3_overseer"):
        res = asyncio.run(review(
            _eset(), _d(ASK), _d(ASK, reason="code cards this"), session_id="s",
            mode="code", _config=cfg, _client_call=_client, _reviewer=object(),
            _fallback=None,
        ))
    assert res.a3_recommendation == ""
    assert any(
        "advisory consult failed (transport)" in r.getMessage() for r in caplog.records
    ), "the advisory failure kind MUST be logged (observability tripwire)"


def test_advisory_no_marker_standard_skips_consult():
    # T3 + ADR-062: the marker band gates the advisory consult too -- a routine natural
    # card (no marker) at STANDARD consults NOWHERE (the CC-parity token economy).
    calls = {"n": 0}

    async def _client(*a, **k):
        calls["n"] += 1
        return A3Verdict("card", "x", 0.9)

    cfg = A3Config(enabled=True, reviewer_agent_id="a1", sensitivity="standard")
    res = asyncio.run(review(
        _eset_nomarker(), _d(ASK), _d(ASK), session_id="s",
        mode="code", _config=cfg, _client_call=_client, _reviewer=object(),
    ))
    assert calls["n"] == 0
    assert res.consulted is False
    assert res.a3_recommendation == ""


def test_never_auto_floor_card_is_outside_authority_no_consult():
    # ADR-063 dec-4: hard-floor / never_auto classes are OUTSIDE reviewer authority in
    # EVERY mode -- a never_auto card is neither promoted nor advised on. No consult.
    calls = {"n": 0}

    async def _client(*a, **k):
        calls["n"] += 1
        return A3Verdict("card", "x", 0.9)

    cfg = A3Config(enabled=True, reviewer_agent_id="a1")
    floor = _d(ASK, never_auto=True, reason="secret path -- always asks")
    res = asyncio.run(review(
        _eset(), _d(ASK, never_auto=True), floor, session_id="s",
        mode="code", _config=cfg, _client_call=_client, _reviewer=object(),
    ))
    assert calls["n"] == 0
    assert res.consulted is False
    assert res.a3_recommendation == ""


def test_auto_recommendation_reason_is_isolated_from_model_facing_result(tmp_path, monkeypatch):
    # A3-R5 / ADR-063 addendum-1 isolation: the reviewer's recommendation reason is
    # USER-render-only -- it rides the DispatchLogEntry (-> ApprovalRequestEvent -> card)
    # but NEVER the model-facing tool result content. Proven through the real dispatch.
    from server.engine_rebuild.stream_events import ToolUseBlock
    from server.engine_rebuild.tool_base import BaseTool, ToolContext, ValidationResult
    from server.engine_rebuild.tool_dispatcher import dispatch_tool_use

    class _Probe(BaseTool):
        @property
        def name(self):
            return "a3_rec_probe"

        def description(self):
            return "recommendation isolation probe (write tool, no path -> ASK_USER)."

        def input_schema(self):
            return {"type": "object", "properties": {}}

        def validate(self, params, ctx):
            return ValidationResult.ok()

        def execute(self, params, ctx):    # demoted card -> never reached
            raise AssertionError("execute() ran despite the demoted card")

    SECRET = "the reviewer noticed a read of a key store then an upload"

    async def _fake_review(eset, pre, fin, **kw):
        # Auto demotes to the pre-yolo ASK_USER card; the recommendation rides the fields.
        return a3_overseer.A3ReviewResult(
            decision=pre, a3_verdict="card", a3_reason=SECRET, consulted=True,
            a3_recommendation="card", a3_recommendation_reason=SECRET,
            a3_recommendation_reviewer="Judge-x",
        )

    monkeypatch.setattr(a3_overseer, "review", _fake_review)

    eng = PermissionEngine(SessionPermConfig(working_dir=str(tmp_path), yolo_mode=True))
    tu = ToolUseBlock(tool_use_id="tu-rec", name="a3_rec_probe", input={})
    ctx = ToolContext(session_id="s", agent_id="agentX", working_dir=str(tmp_path))
    result, log = asyncio.run(
        dispatch_tool_use(tu, ctx, {"a3_rec_probe": _Probe()}, eng)
    )
    assert result.is_error is True
    assert log.error_reason == "permission_ask_user"
    # ISOLATION: the recommendation reason is ABSENT from the model-facing result...
    assert SECRET not in result.content
    # ...but PRESENT on the log entry (the ApprovalRequestEvent / card channel).
    assert log.a3_recommendation == "card"
    assert log.a3_recommendation_reason == SECRET
    assert log.a3_recommendation_reviewer == "Judge-x"


# =========================================================================== #
# A3-R6 (ADR-064) -- REVIEWER RESILIENCE                                       #
# dec 1 advisory failover symmetry / dec 2 explicit fallback selector +        #
# universality / dec 3 consult-status audit completeness / dec 4 off-state.    #
# =========================================================================== #

from server.engine_rebuild.confinement.a3_config import A3_FALLBACK_AUTO
from server.engine_rebuild.confinement.a3_overseer import (
    _resolve_fallback,
    _configured_fallback_id,
    _fallback_note,
    CONSULT_STATUS_NOT_IN_BAND,
    CONSULT_STATUS_DISABLED,
    CONSULT_STATUS_MARKER_FREE,
    CONSULT_STATUS_VERDICT,
)
from server.engine_rebuild.confinement import audit_log as _audit_mod

_A3_CARD_JS = _REPO_ROOT / "js" / "components" / "rebuild-approval-card.js"


# -- T2: config field (default / coerce / plan-preserve / load-save roundtrip) ---------

def test_config_fallback_defaults_to_auto():
    assert A3Config().fallback_reviewer_id == A3_FALLBACK_AUTO == "auto"


def test_plan_config_change_sets_fallback_and_later_posts_preserve_it():
    # dec 2: setting the fallback is a consent-free reviewer-swap-class change; a LATER
    # unrelated POST (here a sensitivity flip) must PRESERVE the fallback (None-preserves).
    c0 = A3Config()
    c1, err = plan_config_change(
        c0, enabled=None, reviewer_agent_id=None, consent=None,
        fallback_reviewer_id="fb-gpt",
    )
    assert err is None and c1.fallback_reviewer_id == "fb-gpt"
    c2, err2 = plan_config_change(
        c1, enabled=None, reviewer_agent_id=None, consent=None, sensitivity="strict",
    )
    assert err2 is None
    assert c2.fallback_reviewer_id == "fb-gpt"   # preserved across the unrelated POST
    assert c2.sensitivity == "strict"


def test_plan_config_change_empty_fallback_coerces_to_auto():
    c1, err = plan_config_change(
        A3Config(fallback_reviewer_id="fb-x"), enabled=None, reviewer_agent_id=None,
        consent=None, fallback_reviewer_id="   ",
    )
    assert err is None and c1.fallback_reviewer_id == "auto"


def test_load_save_roundtrip_preserves_fallback(tmp_path):
    save_a3_config(str(tmp_path), A3Config(reviewer_agent_id="r1", fallback_reviewer_id="fb1"))
    loaded = load_a3_config(str(tmp_path))
    assert loaded.fallback_reviewer_id == "fb1"


def test_load_legacy_file_without_fallback_reads_auto(tmp_path):
    (tmp_path / "a3_overseer.json").write_text(
        json.dumps({"enabled": True, "reviewer_agent_id": "r1", "source": "user"}),
        encoding="utf-8",
    )
    assert load_a3_config(str(tmp_path)).fallback_reviewer_id == "auto"


# -- T2: _resolve_fallback precedence (configured wins / duplicate -> scan / auto -> scan) --

def _install_fallback_env(monkeypatch, resolvable):
    """Wire _resolve_fallback's I/O deps: a bound relay dir, a dummy agent manager,
    a resolve_reviewer that resolves only `resolvable` ids, and an auto-scan sentinel."""
    from server.routes import shared_state
    monkeypatch.setattr(shared_state.state, "relay_dir", "relay", raising=False)
    monkeypatch.setattr("server.agent_manager.get_agent_manager", lambda rd: object())
    monkeypatch.setattr(
        a3_overseer, "resolve_reviewer",
        lambda relay_dir, am, aid: (_rev(aid) if aid in resolvable else None),
    )
    monkeypatch.setattr(
        a3_overseer, "_scan_roster_for_fallback",
        lambda relay_dir, am, exclude: _rev("AUTOSCAN"),
    )


def test_resolve_fallback_configured_wins_when_resolvable(monkeypatch):
    _install_fallback_env(monkeypatch, resolvable={"fb1"})
    cfg = A3Config(reviewer_agent_id="rev1", fallback_reviewer_id="fb1")
    got = _resolve_fallback(set(), cfg, None)
    assert got.agent_id == "fb1"                 # the CONFIGURED fallback, not the scan


def test_resolve_fallback_duplicate_of_primary_falls_to_autoscan(monkeypatch):
    # fallback == the failed primary -> never consult the same reviewer twice -> auto-scan.
    _install_fallback_env(monkeypatch, resolvable={"fb1"})
    cfg = A3Config(reviewer_agent_id="fb1", fallback_reviewer_id="fb1")
    got = _resolve_fallback({"fb1"}, cfg, None)
    assert got.agent_id == "AUTOSCAN"


def test_resolve_fallback_auto_sentinel_uses_autoscan(monkeypatch):
    _install_fallback_env(monkeypatch, resolvable={"fb1"})
    cfg = A3Config(fallback_reviewer_id="auto")
    assert _resolve_fallback(set(), cfg, None).agent_id == "AUTOSCAN"


def test_resolve_fallback_configured_but_unresolvable_falls_to_autoscan(monkeypatch):
    _install_fallback_env(monkeypatch, resolvable=set())   # nothing resolves by id
    cfg = A3Config(fallback_reviewer_id="ghost")
    assert _resolve_fallback(set(), cfg, None).agent_id == "AUTOSCAN"


def test_configured_fallback_id_maps_auto_and_current():
    assert _configured_fallback_id(A3Config(fallback_reviewer_id="auto"), None) is None
    assert _configured_fallback_id(A3Config(fallback_reviewer_id="fb2"), None) == "fb2"
    # defensive: the Current sentinel (not offered by the widget) resolves to the actor.
    assert _configured_fallback_id(
        A3Config(fallback_reviewer_id=a3_config.A3_REVIEWER_CURRENT), "agentZ"
    ) == "agentZ"


# -- T2 UNIVERSALITY: BOTH bands resolve through the ONE _resolve_fallback seam ---------

def test_configured_fallback_governs_both_bands(monkeypatch):
    # The LA universality requirement: a configured fallback governs the PROMOTION band
    # AND the ADVISORY band because both resolve through the single _resolve_fallback seam.
    # Proof: drive review() in an auto PROMOTION and a code ADVISORY, primary failing in
    # both, and assert _resolve_fallback is invoked WITH the configured id in BOTH.
    seen = []

    def _rec_resolve(exclude, config=None, acting=None):
        seen.append(getattr(config, "fallback_reviewer_id", None))
        return _rev("fbCFG")

    monkeypatch.setattr(a3_overseer, "_resolve_fallback", _rec_resolve)

    async def _client(reviewer, payload, *, session_id):
        # primary is object() (no agent_id) -> fail; the resolved fallback -> a verdict.
        if getattr(reviewer, "agent_id", None) == "fbCFG":
            return A3Verdict("card", "stand-in flagged", 0.9)
        return A3Failure("transport", "down")

    cfg = A3Config(enabled=True, reviewer_agent_id="rev1", source="user",
                   fallback_reviewer_id="fbCFG")

    # PROMOTION band (auto, ADR-177): fallback's card verdict returns non-blocking refusal.
    promo = asyncio.run(review(
        _eset(), _d(ASK), _d(SAFE), session_id="s",
        mode="auto", _config=cfg, _client_call=_client, _reviewer=object(),
    ))
    # ADVISORY band (code): decision VERBATIM + the fallback's rec attached.
    adv = asyncio.run(review(
        _eset(), _d(ASK), _d(ASK, reason="code cards this"), session_id="s",
        mode="code", _config=cfg, _client_call=_client, _reviewer=object(),
    ))
    assert seen == ["fbCFG", "fbCFG"]                     # the configured id in BOTH bands
    assert promo.decision.tier is BLOCK
    assert promo.fallback_reviewer_id == "fbCFG"
    assert "stand-in flagged" in promo.decision.reason
    assert adv.a3_recommendation == "card"
    assert adv.a3_recommendation_reviewer == "Judge-fbCFG"
    assert adv.decision.tier is ASK and adv.decision.never_auto is False   # verbatim


# -- T1: advisory FAILOVER SYMMETRY (the R5 "advisory takes no failover" is SUPERSEDED) --

def test_advisory_primary_fails_fallback_verdict_attaches_recommendation():
    # dec 1: advisory + primary fails + fallback VERDICT -> the recommendation attaches
    # (from the stand-in), the DECISION is still returned VERBATIM (never raised/blocked),
    # the substitution triple rides for the audit, consult-status is a plain verdict.
    seq = []

    async def _client(reviewer, payload, *, session_id):
        seq.append(getattr(reviewer, "agent_id", "primary"))
        if len(seq) == 1:
            return A3Failure("transport", "refused")
        return A3Verdict("refuse_recommend", "reaches the network after a key read", 0.9)

    cfg = A3Config(enabled=True, reviewer_agent_id="rev1", source="user")
    final = _d(ASK, reason="code cards this")
    res = asyncio.run(review(
        _eset(), _d(ASK), final, session_id="s",
        mode="code", _config=cfg, _client_call=_client,
        _reviewer=object(), _fallback=_rev("fb2"),
    ))
    assert res.decision is final                          # VERBATIM -- advisory never raises
    assert res.decision.never_auto is False
    assert res.a3_recommendation == "refuse_recommend"
    assert res.a3_recommendation_reviewer == "Judge-fb2"  # the stand-in names itself
    assert "network" in res.a3_recommendation_reason
    assert res.substituted is True
    assert res.fallback_reviewer_id == "fb2"
    assert res.a3_consult_status == CONSULT_STATUS_VERDICT
    assert res.a3_reviewer_unavailable is False            # a rec WAS produced -> no hint


def test_advisory_double_failure_strip_less_card_and_unavailable_flag():
    # dec 1 + dec 4: advisory + BOTH attempts fail -> strip-less card (decision VERBATIM,
    # fail-safe unchanged), NO recommendation, the failure RECORDED, and the card-hint flag
    # set (a review was expected but the consult failed after failover).
    async def _client(reviewer, payload, *, session_id):
        return A3Failure("timeout", "slow")

    cfg = A3Config(enabled=True, reviewer_agent_id="rev1", source="user")
    final = _d(ASK, reason="code cards this")
    res = asyncio.run(review(
        _eset(), _d(ASK), final, session_id="s",
        mode="code", _config=cfg, _client_call=_client,
        _reviewer=object(), _fallback=_rev("fb2"),
    ))
    assert res.decision is final                          # VERBATIM, never raised
    assert res.a3_recommendation == ""                    # strip-less
    assert res.a3_consult_status == "advisory_failed:timeout"
    assert res.a3_reviewer_unavailable is True


# -- T3: consult-status vocabulary -- one tripwire per status value (table-driven) -------

@pytest.mark.parametrize("scenario", ["not_in_band", "disabled", "marker_free", "verdict",
                                      "failed_after_failover", "advisory_failed"])
def test_consult_status_vocabulary_per_value(scenario):
    async def _fail(*a, **k):
        return A3Failure("transport", "down")

    async def _verdict(*a, **k):
        return A3Verdict("card", "flagged", 0.9)

    if scenario == "not_in_band":
        res = asyncio.run(review(
            _eset(), _d(SAFE), _d(SAFE), session_id="s", mode="auto",
            _config=A3Config(enabled=True, reviewer_agent_id="r1"),
        ))
        assert res.a3_consult_status == CONSULT_STATUS_NOT_IN_BAND

    elif scenario == "disabled":
        res = asyncio.run(review(
            _eset(), _d(ASK), _d(SAFE), session_id="s", mode="auto",
            _config=A3Config(enabled=False, reviewer_agent_id="r1"),
        ))
        assert res.a3_consult_status == CONSULT_STATUS_DISABLED

    elif scenario == "marker_free":
        res = asyncio.run(review(
            _eset_nomarker(), _d(ASK), _d(SAFE), session_id="s", mode="auto",
            _config=A3Config(enabled=True, reviewer_agent_id="r1", sensitivity="standard"),
            _client_call=_verdict, _reviewer=object(),
        ))
        assert res.a3_consult_status == CONSULT_STATUS_MARKER_FREE

    elif scenario == "verdict":
        res = asyncio.run(review(
            _eset(), _d(ASK), _d(SAFE), session_id="s", mode="auto",
            _config=A3Config(enabled=True, reviewer_agent_id="r1"),
            _client_call=_verdict, _reviewer=_rev("r1"),
        ))
        assert res.a3_consult_status == CONSULT_STATUS_VERDICT

    elif scenario == "failed_after_failover":
        res = asyncio.run(review(
            _eset(), _d(ASK), _d(SAFE), session_id="s", mode="auto",
            _config=A3Config(enabled=True, reviewer_agent_id="r1", source="user"),
            _client_call=_fail, _reviewer=object(), _fallback=_rev("fb2"),
        ))
        assert res.a3_consult_status == "failed_after_failover:transport"

    elif scenario == "advisory_failed":
        res = asyncio.run(review(
            _eset(), _d(ASK), _d(ASK, reason="code cards"), session_id="s", mode="code",
            _config=A3Config(enabled=True, reviewer_agent_id="r1", source="user"),
            _client_call=_fail, _reviewer=object(), _fallback=_rev("fb2"),
        ))
        assert res.a3_consult_status == "advisory_failed:transport"


# -- T3: audit_log carries the consult-status (additive kwarg, mirrors a3_substitution) --

def test_audit_record_accepts_a3_consult_status(tmp_path):
    log = AuditLog(base_dir=tmp_path)
    log.record(
        "sess", mode="auto", tool_name="bash", tier="SAFE_AUTO",
        never_auto=False, promoted=True, reason="ran unreviewed", resolved_path="/ws/x",
        a3_verdict=None, a3_consult_status="failed_after_failover:transport",
    )
    entry = json.loads((tmp_path / "sess.jsonl").read_text(encoding="utf-8").strip())
    # THE priority item: a null a3_verdict is no longer the only record of a failed consult.
    assert entry["a3_verdict"] is None
    assert entry["a3_consult_status"] == "failed_after_failover:transport"


def test_audit_record_a3_consult_status_optional(tmp_path):
    log = AuditLog(base_dir=tmp_path)
    log.record("sess", mode="auto", tool_name="bash", tier="SAFE_AUTO",
               never_auto=False, promoted=True, reason="r", resolved_path=None)
    entry = json.loads((tmp_path / "sess.jsonl").read_text(encoding="utf-8").strip())
    assert entry["a3_consult_status"] is None


# -- T4(b): the reviewer-unavailable hint flag rides the ASK_USER log -> card (isolated) --

def test_reviewer_unavailable_flag_reaches_the_card_log_only(tmp_path, monkeypatch):
    from server.engine_rebuild.stream_events import ToolUseBlock
    from server.engine_rebuild.tool_base import BaseTool, ToolContext, ValidationResult
    from server.engine_rebuild.tool_dispatcher import dispatch_tool_use

    class _Probe(BaseTool):
        @property
        def name(self):
            return "a3_unavail_probe"

        def description(self):
            return "reviewer-unavailable probe (write tool, no path -> ASK_USER)."

        def input_schema(self):
            return {"type": "object", "properties": {}}

        def validate(self, params, ctx):
            return ValidationResult.ok()

        def execute(self, params, ctx):
            raise AssertionError("execute() ran despite the card")

    async def _fake_review(eset, pre, fin, **kw):
        # A user-source promotion whose consult failed after failover -> fail-safe card
        # with the hint flag set and NO recommendation.
        return a3_overseer.A3ReviewResult(
            decision=a3_overseer._verdict_to_decision(
                fin, a3_overseer.A3Failure("transport", "down")
            ),
            a3_verdict="transport", a3_reason="down", consulted=True,
            a3_consult_status="failed_after_failover:transport",
            a3_reviewer_unavailable=True,
        )

    monkeypatch.setattr(a3_overseer, "review", _fake_review)
    eng = PermissionEngine(SessionPermConfig(working_dir=str(tmp_path), yolo_mode=True))
    tu = ToolUseBlock(tool_use_id="tu-unavail", name="a3_unavail_probe", input={})
    ctx = ToolContext(session_id="s", agent_id="agentX", working_dir=str(tmp_path))
    result, log = asyncio.run(
        dispatch_tool_use(tu, ctx, {"a3_unavail_probe": _Probe()}, eng)
    )
    assert log.error_reason == "permission_ask_user"
    assert log.a3_reviewer_unavailable is True         # rides the card channel
    assert log.a3_recommendation == ""                 # strip-less: no rec on a failed consult


# -- T4: static tripwires (Tier B): the off-state-clean guard + the fallback widget copy --

def test_card_hint_is_guarded_off_when_reviewer_not_unavailable():
    # dec 4: a deliberately-OFF reviewer sends a3_reviewer_unavailable=False -> the hint
    # renderer returns null -> the card renders clean (NO hint, NO strip). Locked at source.
    js = _A3_CARD_JS.read_text(encoding="utf-8")
    assert "if (!eventData.a3_reviewer_unavailable) return null;" in js
    assert "Reviewer unavailable" in js
    assert "a3_reviewer_unavailable" in js


def test_settings_widget_has_fallback_dropdown():
    js = _A3_SETTINGS_JS.read_text(encoding="utf-8")
    assert "Fallback reviewer" in js
    assert "fallback_reviewer_id" in js
    assert "Automatic" in js


# -- T5: polish -- the fallback note passes the audit scrub class; corrupt config is safe --

def test_fallback_note_passes_the_audit_scrub_class():
    # T5: the _fallback_note carries a reviewer DISPLAY NAME; a token-shaped name must be
    # scrubbed by the SAME scrub the audit reasons pass through (the note rides decision.reason
    # -> the audit sink scrubs it). Confirm the scrub class catches it.
    poisoned = _RR(agent_id="x", model="m", api_key="k", provider=Provider.ANTHROPIC,
                   base_url="", display_name="sk-abcdef0123456789abcdef")
    note = _fallback_note(poisoned)
    assert "sk-abcdef0123456789" in note                  # present pre-scrub
    assert "[scrubbed]" in _audit_mod._scrub(note)        # scrubbed by the audit sink's class
    assert "sk-abcdef0123456789" not in _audit_mod._scrub(note)


def test_corrupt_a3_config_logs_and_safe_defaults(tmp_path, caplog):
    import logging
    (tmp_path / "a3_overseer.json").write_text("{not valid json", encoding="utf-8")
    with caplog.at_level(logging.WARNING, logger="server.engine_rebuild.confinement.a3_config"):
        cfg = load_a3_config(str(tmp_path))
    # never crashes; degrades to the fresh default (ON, source=default, fallback=auto).
    assert cfg.enabled is True and cfg.source == "default"
    assert cfg.fallback_reviewer_id == "auto"
    assert any("unreadable" in r.getMessage() for r in caplog.records)


# =========================================================================== #
# R6-review folds (2026-07-20): the except-path :error status (R6-CQ minor)    #
# and the auto+repl natural-advisory card (R5-CQ minor -- docstring scenario). #
# =========================================================================== #

def test_internal_error_sets_error_suffixed_consult_status_both_bands(monkeypatch):
    # The outer except guard must stamp the :error kind on the consult status so a
    # post-hoc review can distinguish an internal fault from a reachability failure.
    def _boom(config, effect_set):
        raise RuntimeError("internal fault")

    # e2-s1 T3: the injected seam was RENAMED (_should_consult -> _consult_decision,
    # which now also reports WHICH skip a skip was). Behaviour under test -- the outer
    # except guard stamping the :error kind -- is unchanged; only the name the raise is
    # injected at moved. Reported in the e2-s1 handback per the dispatch's
    # relocation-is-not-regression rail rather than edited silently.
    monkeypatch.setattr(a3_overseer, "_consult_decision", _boom)
    cfg = A3Config(enabled=True, reviewer_agent_id="a1", source="user")

    # PROMOTION band (auto): fail-safe cards + failed_after_failover:error.
    promo = asyncio.run(review(
        _eset(), _d(ASK), _d(SAFE), session_id="s",
        mode="auto", _config=cfg, _client_call=None, _reviewer=object(),
    ))
    assert promo.a3_consult_status == "failed_after_failover:error"
    assert promo.decision.never_auto is True          # internal errors always card

    # ADVISORY band (code): card verbatim, strip-less, advisory_failed:error.
    adv = asyncio.run(review(
        _eset(), _d(ASK), _d(ASK, reason="code cards this"), session_id="s",
        mode="code", _config=cfg, _client_call=None, _reviewer=object(),
    ))
    assert adv.a3_consult_status == "advisory_failed:error"
    assert adv.a3_recommendation == ""
    assert adv.decision.never_auto is False           # advisory never degraded


def test_auto_natural_card_gets_advisory_recommendation_decision_verbatim():
    # ADR-177 (amends ADR-063 dec-1): in auto mode, even a repl/natural ask is decided
    # by the reviewer (card -> non-blocking auto refusal; allow -> runs).
    async def _client(*a, **k):
        return A3Verdict("card", "repl action deserves a look", 0.7)

    cfg = A3Config(enabled=True, reviewer_agent_id="a1")
    final = _d(ASK, reason="repl cards in auto")
    res = asyncio.run(review(
        _eset(), _d(ASK), final, session_id="s",
        mode="auto", _config=cfg, _client_call=_client, _reviewer=object(),
    ))
    assert res.decision.tier is BLOCK
    assert "repl action deserves a look" in res.decision.reason
    assert res.a3_consult_status == "verdict"


# =========================================================================== #
# A3-R7 SLICE B -- REVIEWER SIGHT: the three-hop source thread.                #
#                                                                             #
# The payload rendering itself is pinned in tests/test_a3_client.py. What is   #
# pinned HERE is the PLUMBING: the source has to survive every hop between the #
# dispatcher and the reviewer, and a break at any one of them reproduces the   #
# incident exactly -- an overseer voting on an action it cannot see.           #
# =========================================================================== #

def _repl_eset():
    # The shape effects._resolve_shell returns for repl (source-verified): the cwd
    # EXECUTE effect, resolution_incomplete pinned False BY DESIGN, and the honest
    # analysis_skipped flag carrying "not analysed" -- which trips band marker (e),
    # so this consults at STANDARD like the real thing.
    return EffectSet(
        "repl", (Effect("/ws", "EXECUTE", "cwd"),), (), (),
        False, ("Python code: file effects not analyzed",), analysis_skipped=True,
    )


def _payload_capture():
    seen = {}

    async def _client(reviewer, payload, *, session_id):
        seen["payload"] = payload
        return A3Verdict("allow", "nothing seen", 0.9)

    return seen, _client


def test_review_threads_the_source_into_the_consult_payload():
    # Hop 2->3. review() is the only caller of build_review_payload, so a dropped
    # keyword here silently reverts the whole slice: the reviewer keeps being
    # consulted, keeps answering, and is once again judging an empty effects list.
    seen, client = _payload_capture()
    cfg = A3Config(enabled=True, reviewer_agent_id="a1")
    asyncio.run(review(
        _repl_eset(), _d(ASK), _d(SAFE), session_id="s", mode="bypass",
        _config=cfg, _client_call=client, _reviewer=object(),
        tool_input={"code": "import socket; socket.create_connection(('x.example', 80))"},
    ))
    assert "socket.create_connection" in seen["payload"]


def test_review_without_tool_input_still_consults_on_the_pre_slice_payload():
    # The parameter is ADDITIVE (the discipline effects.py:48-57 documents for
    # analysis_skipped): every construction that predates this slice keeps working,
    # and omitting it degrades to less sight -- never to an error on the hot path.
    seen, client = _payload_capture()
    cfg = A3Config(enabled=True, reviewer_agent_id="a1")
    res = asyncio.run(review(
        _repl_eset(), _d(ASK), _d(SAFE), session_id="s", mode="bypass",
        _config=cfg, _client_call=client, _reviewer=object(),
    ))
    assert res.a3_consult_status == "verdict"
    assert "repl" in seen["payload"]


def test_dispatcher_call_site_threads_the_tool_input():
    # Hop 1, Tier B (universal-test-discipline sec-8): dispatch_tool_call's A3 consult
    # sits behind the permission engine, the confinement gate and a live mode lookup,
    # so driving it end to end from here would test that stack rather than this hop.
    # The regression this guards is narrow and textual -- a dropped keyword argument
    # at ONE call site -- and it is exactly the break the two behavioural tests above
    # cannot see, because they inject the value the dispatcher is supposed to supply.
    from pathlib import Path
    from server.engine_rebuild import tool_dispatcher as _td
    src = Path(_td.__file__).read_text(encoding="utf-8")   # CWD-independent
    start = src.index("a3_overseer.review(") + len("a3_overseer.review")
    depth, end = 0, start
    for i in range(start, len(src)):           # balance to the call's own closing paren
        if src[i] == "(":
            depth += 1
        elif src[i] == ")":
            depth -= 1
            if depth == 0:
                end = i
                break
    call = src[start:end]
    assert "tool_input=params" in call, (
        "the dispatcher no longer hands the tool input to the overseer -- the reviewer "
        "is judging actions it cannot see (the A3-R7 incident)"
    )


# =========================================================================== #
# e2-s1 R2 / TRIPWIRE A -- the Security tab reports presence AT THE WRITE.     #
#                                                                             #
# The gap, found by live smoke 2026-07-30: presence was reported only when the #
# tab RENDERED. The control plane counts that report for INTERACTION_TTL_      #
# SECONDS, so a person who opened the tab and then actually READ the           #
# deliberately long three-part warning -- copy that exists to slow them down   #
# -- fell outside the window, and their genuine confirmation was routed to the #
# staged-and-alarmed path meant for a write that arrived with nobody at the    #
# keyboard. The feature designed to tell a human apart from an absent one      #
# cried wolf on the single most predictable human path.                        #
#                                                                             #
# Tier B (universal-test-discipline sec-8): there is no JS runner on the       #
# pytest side, so this reads the source. It asserts the PROPERTY -- every call #
# of the config-POST helper is sequenced AFTER a presence report in the same   #
# expression chain -- and DERIVES both helper names from the file rather than  #
# restating today's spelling, so a rename cannot silently un-pin it (ADR-072). #
#                                                                             #
# HONEST SCOPE, stated so a green run is not over-read: this pins              #
# security-tab.js ONLY. The A3 overseer widget                                 #
# (js/components/settings-tabs/a3-overseer-settings.js) writes to the same     #
# a3-config route through its own helper -- the R2 implementer named that gap  #
# rather than improvising outside its territory, and it is now closed by       #
# TRIPWIRE A PART 2 at the end of this file. Both files are pinned; neither    #
# test covers the other's, which is why there are two.                         #
# =========================================================================== #

_SECURITY_TAB_JS = _REPO_ROOT / "js" / "components" / "settings-tabs" / "security-tab.js"


def _security_tab_methods(src):
    """The file's prototype-method bodies, keyed by name. Each chunk runs to the next
    prototype assignment -- an approximation of a body, but an exact one for the only
    question asked below: which method owns which fetch."""
    import re
    out = {}
    for chunk in re.split(r"\n\s*SecurityTab\.prototype\.", src)[1:]:
        m = re.match(r"(\w+)", chunk)
        if m:
            out[m.group(1)] = chunk
    return out


def _security_tab_report_and_post_helpers():
    """Derive (source, presence-report helper, config-POST helper) from the file.

    Uniqueness AND completeness are both asserted: if a SECOND config-POST helper ever
    appears, the property test below would silently cover only one of them, which is
    the failure mode that lets half a write path drift back out of the fix."""
    src = _SECURITY_TAB_JS.read_text(encoding="utf-8")
    methods = _security_tab_methods(src)
    reporters = sorted(n for n, b in methods.items() if "fetch(INTERACTION_URL" in b)
    posters = sorted(
        n for n, b in methods.items()
        if "fetch(CONFIG_URL" in b and "method: 'POST'" in b
    )
    assert len(reporters) == 1, (
        f"expected exactly one presence-report helper in security-tab.js, found {reporters}"
    )
    assert len(posters) == 1, (
        f"expected exactly one config-POST helper in security-tab.js, found {posters}"
    )
    return src, reporters[0], posters[0]


def test_security_tab_reports_presence_before_every_config_write():
    import re
    src, reporter, poster = _security_tab_report_and_post_helpers()

    # report -> .then -> post. The `.then` is load-bearing and not decoration: firing
    # the two alongside each other races them, and the sibling path
    # (js/components/settings-tabs/security-alert.js) chains for exactly that reason.
    chain_re = re.compile(
        r"\b" + reporter + r"\s*\([^)]*\)"          # the presence report ...
        r"[\s\S]{0,200}?\.then\("                   # ... sequenced ahead of ...
        r"[\s\S]{0,200}?\b" + poster + r"\s*\("     # ... the config POST
    )
    # A span that crosses a prototype assignment has left the write path and merely
    # caught two unrelated statements in one window.
    chains = [m for m in chain_re.finditer(src) if "SecurityTab.prototype." not in m.group(0)]

    calls = [
        m.start() for m in re.finditer(r"\b" + poster + r"\s*\(", src)
        if not src[:m.start()].endswith("SecurityTab.prototype.")
    ]
    assert calls, f"no call of {poster}() found -- the tripwire would pass vacuously"
    assert chains, (
        f"security-tab.js posts the config change without reporting presence first: no "
        f"{reporter}() -> .then() -> {poster}() chain in the file. A human who reads the "
        f"warning copy for longer than the interaction TTL gets their own confirmation "
        f"staged and alarmed (e2-s1 smoke, candidate FAIL 1)."
    )
    uncovered = [i for i in calls if not any(m.start() <= i < m.end() for m in chains)]
    assert not uncovered, (
        f"{len(uncovered)} of {len(calls)} {poster}() call site(s) are not preceded by a "
        f"{reporter}() in the same chain (offsets {uncovered}) -- a write path that "
        f"bypasses the presence report is the whole defect coming back."
    )

# =========================================================================== #
# e2-s1 R2 / TRIPWIRE B -- the typed confirm word leaves in NO control-plane   #
# response body.                                                              #
#                                                                             #
# The module's own comment states the policy: this surface is model-reachable, #
# handing the word back on request "made the ritual a lookup", and a control-  #
# plane response should not answer "what do I have to type". The GET was       #
# cleaned for that reason -- and shipped with nothing pinning it, while the    #
# 400 hint twenty lines below went on interpolating the word verbatim.         #
#                                                                             #
# Nothing in the suite pinned the word OUT of anything; the only test naming   #
# it pins it INTO the shipped modal copy, where it belongs by design (its      #
# control value is the typed human act, not obscurity). This is the missing    #
# half: absent from every response body the control plane can return.          #
# =========================================================================== #

_SECURITY_ROUTES_PY = _REPO_ROOT / "server" / "routes" / "engine_rebuild_security.py"

# The battery below drives _apply_a3_config through every return path it has. The
# number is the ENFORCER, not documentation: a new branch makes the AST disagree with
# it and reddens, so a response body added later cannot slip past the battery
# unexamined (ADR-072 -- an enumeration needs something that fails on ABSENCE).
_APPLY_A3_CONFIG_RETURN_PATHS = 5


def _apply_a3_config_return_count():
    import ast
    tree = ast.parse(_SECURITY_ROUTES_PY.read_text(encoding="utf-8"))
    fn = next(
        n for n in ast.walk(tree)
        if isinstance(n, ast.FunctionDef) and n.name == "_apply_a3_config"
    )
    return len([n for n in ast.walk(fn) if isinstance(n, ast.Return)])


def test_apply_a3_config_has_no_return_path_the_word_battery_misses():
    # The coverage guard for the battery below. It is green by construction today; it
    # earns its place the day someone adds a fifth response body.
    found = _apply_a3_config_return_count()
    assert found == _APPLY_A3_CONFIG_RETURN_PATHS, (
        f"_apply_a3_config now has {found} return paths, not "
        f"{_APPLY_A3_CONFIG_RETURN_PATHS}. Drive the new one through "
        f"test_consent_word_absent_from_every_control_plane_body and update the count "
        f"-- an unexercised response body is where the confirm word gets back out."
    )


def test_consent_word_absent_from_every_control_plane_body(tmp_path, monkeypatch):
    import json
    import server.agent_manager as am_mod
    from server.routes import engine_rebuild_security as sec

    monkeypatch.setattr(am_mod, "get_agent_manager", lambda rd: _AMRoster())
    relay = str(tmp_path)
    save_a3_config(relay, A3Config(enabled=True, reviewer_agent_id="rev1", source="user"))

    bodies = []

    # The GET view -- the surface the original rider 15(a) cleanup addressed.
    bodies.append(("GET a3-config", sec._a3_config_body(load_a3_config(relay), relay)))

    # _apply_a3_config path 1/4 -- a class the design forbids switching off.
    status, body = sec._apply_a3_config({"disabled_classes": ["failclosed"]}, relay)
    assert status == 400 and body["error"] == "a3_class_not_toggleable"
    bodies.append(("400 non-toggleable", body))

    # _apply_a3_config path 2/4 -- disable without consent. THE path that leaked: the
    # hint used to hand back the word to anyone who asked for it wrongly once.
    status, body = sec._apply_a3_config({"enabled": False}, relay)
    assert status == 400 and body["error"] == "a3_disable_consent_required"
    bodies.append(("400 consent required", body))

    # _apply_a3_config path 3/4 -- staged, no human in the Security tab. (The autouse
    # fixture reports presence for the rest of this module; this path needs its absence.)
    sec._reset_security_staging_for_tests()
    status, body = sec._apply_a3_config({"sensitivity": "strict"}, relay)
    assert status == 202 and body["staged"] is True
    bodies.append(("202 staged", body))
    sec._record_ui_interaction()

    # _apply_a3_config path 4/4 -- the applied body.
    status, body = sec._apply_a3_config({"reviewer_agent_id": "rev2"}, relay)
    assert status == 200
    bodies.append(("200 applied", body))

    # _apply_a3_config path 5/5 -- the save REFUSED because a command still
    # running changed the file (permsafe-B round 2, spec R2-4).
    from server.engine_rebuild.confinement import a3_config as a3_mod
    from server.engine_rebuild.confinement.protected_integrity import TamperedDuringSave

    def _refused(*_a, **_k):
        raise TamperedDuringSave(tmp_path / "a3_overseer.json")

    monkeypatch.setattr(a3_mod, "save_a3_config", _refused)
    status, body = sec._apply_a3_config({"reviewer_agent_id": "rev3"}, relay)
    assert status == 409 and body["reason"] == "tampered_during_save"
    bodies.append(("409 refused", body))

    for label, body in bodies:
        assert A3_DISABLE_CONSENT_WORD not in json.dumps(body), (
            f"the {label} response body discloses the typed confirm word "
            f"{A3_DISABLE_CONSENT_WORD!r}. This surface is model-reachable; a control-"
            f"plane response must not answer 'what do I have to type'."
        )


# =========================================================================== #
# e2-s1 R2 FOLLOW-UP / TRIPWIRE A, PART 2 -- the A3 overseer widget also       #
# reports presence at the write.                                              #
#                                                                             #
# The R2 implementer correctly refused to improvise outside its territory and #
# reported the gap instead: the dispatch's coverage sentence (Planner-written) #
# claimed the master toggle, sensitivity, and reviewer selection were covered  #
# by the security-tab fix. They are not -- they live in this widget, which     #
# writes the SAME a3-config route through its own helper, and the smoke        #
# finding reproduced unchanged on all five of its call sites. The claim was    #
# asserted without reading the call graph; this is the pin that makes the      #
# claim true and keeps it true.                                               #
# =========================================================================== #


def _a3_widget_methods(src):
    """The widget's class-method bodies, keyed by name. Class syntax here, not the
    prototype assignments security-tab.js uses -- hence a separate splitter."""
    import re
    parts = re.split(r"\n    (?:async\s+)?(\w+)\s*\(", src)
    return {parts[i]: parts[i + 1] for i in range(1, len(parts) - 1, 2)}


def test_a3_widget_routes_every_config_write_through_one_helper():
    """Completeness before ordering: if a SECOND writer appears, the ordering pin
    below would cover only one of them -- which is exactly how half a write path
    drifts back out of a fix."""
    src = _A3_SETTINGS_JS.read_text(encoding="utf-8")
    methods = _a3_widget_methods(src)
    posters = sorted(
        n for n, b in methods.items()
        if "A3_CONFIG_URL" in b and "method: 'POST'" in b
    )
    assert posters == ["post"], (
        f"expected exactly one config-POST helper in a3-overseer-settings.js, found {posters}"
    )
    # ... and no write may bypass it.
    stray = [
        n for n, b in methods.items()
        if n != "post" and "method: 'POST'" in b
    ]
    assert not stray, (
        f"these methods POST outside the single write helper: {stray} -- each one "
        "escapes the presence report the helper performs"
    )


def test_a3_widget_reports_presence_before_the_config_write():
    src = _A3_SETTINGS_JS.read_text(encoding="utf-8")
    body = _a3_widget_methods(src)["post"]

    assert "A3_INTERACTION_URL" in body, (
        "a3-overseer-settings.js posts the config change without reporting presence "
        "first. Its five call sites (reviewer, fallback reviewer, sensitivity, enable, "
        "disable-with-consent) all reach the same a3-config route, so a human who takes "
        "normal time over any of them gets their own change staged and alarmed -- the "
        "e2-s1 smoke finding, on the controls the R2 fix did not reach."
    )
    report_at = body.index("A3_INTERACTION_URL")
    write_at = body.index("A3_CONFIG_URL")
    assert report_at < write_at, (
        "the presence report must precede the config write, not follow it"
    )
    # Awaited, not fired alongside: firing both races them and the TTL window becomes
    # a coin flip. The sibling paths chain for exactly this reason.
    assert "await fetch(A3_INTERACTION_URL" in body, (
        "the presence report must be awaited before the write -- an unawaited report "
        "races the POST it exists to precede"
    )
