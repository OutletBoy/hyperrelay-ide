"""Epic B Slice B5-iii-b2 -- HONEST provider surfaces (sec-14).

Three honesty defects closed here, each with its own mutant-guarded section:

  TASK 1 -- grok-4.5 reasoning_effort, END-TO-END. docs.x.ai (re-verified
    2026-07-13) confirms grok-4.5 exposes reasoning_effort {low, medium, high}
    (high = provider default). The old effort_system blanket
    ``startswith("grok-4") -> {}`` rule swallowed it. The knob must work on the
    WIRE (resolve_effort_for_provider emits the param) AND light the UI dropdown
    -- both from ONE truth: agent_capabilities' behavioral probe IS a call to
    resolve_effort_for_provider, so a single _resolve_xai fix aligns them. grok-4
    base + grok-4-1-fast* keep {} (they 400 on the param); grok-3 (no listed levels) sends none since modelsense-floor attempt 3.

  TASK 2 -- info cards describe ONLY controls that render. The openai + xai
    cog-help cards say "the effort dropdown above" even when the dropdown is
    gated OFF for the model -> a fake affordance (sec-14 / ADR-026 silent-lie
    class). Static tripwire: the dropdown sentence is conditioned on the SAME
    supports_reasoning_effort truth the dropdown itself uses.

  TASK 3 -- Google error-class split. Three empirically-proven 4xx classes (LA
    live-verified 2026-07-12) that share the generic surface now get DISTINCT,
    actionable messages: 429 prepay-wallet (billing, not a rate limit), 403
    API_KEY_SERVICE_BLOCKED (key restricted to the other Google API surface),
    404 model-not-found (possibly discontinued -- spec Sec-15 pt-3). Streaming,
    retry classification, and event ordering are untouched.

Oracle provenance (ADR-022): docs.x.ai for the grok effort matrix; the LA's
2026-07-12 live-verified error bodies for the Google taxonomy; the honest-gate
intent (never present a control that is not rendered) for Task 2 -- NEVER the
code under test. No live network in any test.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from google.genai import errors as genai_errors

from server.engine_rebuild.agent_capabilities import preview_capabilities
from server.engine_rebuild.effort_system import (
    EffortLevel,
    resolve_effort_for_provider,
)
from server.engine_rebuild.google_stream import _google_client_error_message
from server.engine_rebuild.model_router import get_model_config

_REPO_ROOT = Path(__file__).resolve().parents[2]
_COG_PARAMS_JS = _REPO_ROOT / "js" / "components" / "cognitive-params.js"


# ===========================================================================
# TASK 1 -- grok-4.5 reasoning_effort, end-to-end (resolver truth)
# ===========================================================================

def _xai_effort(model_id: str, level: EffortLevel) -> dict:
    """Resolve provider-native effort kwargs for an xAI model at *level*."""
    return resolve_effort_for_provider(level, get_model_config(model_id))


@pytest.mark.parametrize(
    "level, expected",
    [
        (EffortLevel.LOW, "low"),
        (EffortLevel.MEDIUM, "medium"),
        (EffortLevel.HIGH, "high"),
        # MAX has no opus-tier ceiling on grok -> downgraded to the grok "high".
        (EffortLevel.MAX, "high"),
    ],
)
def test_grok_4_5_emits_reasoning_effort_per_level(level, expected):
    assert _xai_effort("grok-4.5", level) == {"reasoning_effort": expected}


def test_grok_4_5_minimal_has_no_knob():
    # docs.x.ai lists low/medium/high only; MINIMAL is not user-reachable for
    # xAI and has no provider mapping -> honest empty (no fabricated tier).
    assert _xai_effort("grok-4.5", EffortLevel.MINIMAL) == {}


# --- Mutant guards: a startswith("grok-4.5") carve-out must NOT leak onto the
#     grok-4 / grok-4-1-fast* / grok-4-fast family (they 400 on the param). ---

@pytest.mark.parametrize(
    "model_id",
    ["grok-4", "grok-4-fast", "grok-4-1-fast", "grok-4-1-fast-reasoning"],
)
@pytest.mark.parametrize(
    "level",
    [EffortLevel.LOW, EffortLevel.MEDIUM, EffortLevel.HIGH, EffortLevel.MAX],
)
def test_grok_4_family_stays_empty(model_id, level):
    assert _xai_effort(model_id, level) == {}


def test_grok_3_is_sent_no_level_its_row_does_not_list():
    # modelsense-floor attempt 3, item 5: xAI levels come from the row's
    # effort_tiers, never the name. The grok-3 rows list none -- the xAI model
    # list read 2026-09-27 (docs.x.ai/docs/models) no longer lists grok-3 at
    # all -- so the old name-derived soft binary (HIGH -> "high") is gone and
    # grok-3 gets the safe floor: no reasoning field at any level.
    for level in (EffortLevel.LOW, EffortLevel.MEDIUM, EffortLevel.HIGH, EffortLevel.MAX):
        assert _xai_effort("grok-3", level) == {}


# ===========================================================================
# TASK 1 -- grok-4.5 reasoning_effort, end-to-end (UI knob visibility truth)
# ===========================================================================
# The cognitive-params effort dropdown renders IFF
# capability.supports_reasoning_effort. That flag is a BEHAVIORAL PROBE of the
# same resolver (agent_capabilities._shape_capabilities) -- so the wire fix
# lights the UI knob from ONE source (no separate axis seed; grok-4.5
# longest-prefix-matches the grok-4 manifest entry, thinking_supported=True, so
# the effort capability gate already passes).

def test_grok_4_5_capability_probe_reports_effort_knob():
    cap = preview_capabilities("xai", "grok-4.5")
    assert cap["supports_reasoning_effort"] is True
    assert cap["provider"] == "xai"


def test_grok_4_capability_probe_still_hides_effort_knob():
    # grok-4 auto-reasons -> no knob -> dropdown stays hidden (unchanged).
    cap = preview_capabilities("xai", "grok-4")
    assert cap["supports_reasoning_effort"] is False


# ===========================================================================
# TASK 2 -- info cards describe ONLY controls that render (static tripwire)
# ===========================================================================
# Oracle: the honest-gate intent -- a card may reference the effort dropdown
# ONLY when the dropdown renders for this model. The dropdown gate is
# capability.supports_reasoning_effort; the openai + xai card bodies must be
# conditioned on that SAME truth (not printed unconditionally).

def _cog_params_source() -> str:
    return _COG_PARAMS_JS.read_text(encoding="utf-8")


def test_openai_card_body_gated_on_effort_capability():
    src = _cog_params_source()
    assert "const openaiBody = supportsEffort" in src, (
        "openai card must be conditioned on supports_reasoning_effort, not "
        "unconditionally claim the effort dropdown exists"
    )


def test_xai_card_body_gated_on_effort_capability():
    src = _cog_params_source()
    assert "const xaiBody = supportsEffort" in src, (
        "xai card must be conditioned on supports_reasoning_effort so grok-4 "
        "(auto-reasons, no dropdown) never reads 'the dropdown above'"
    )


def test_provider_panels_derive_effort_gate_from_capability():
    src = _cog_params_source()
    # The panel builder must read the SAME capability flag the dropdown uses
    # (single-source, ADR-026), not a re-derived provider heuristic.
    assert "supportsEffort = !!capability.supports_reasoning_effort" in src
    # At least two derivations of the gate now exist (renderRoot + the panels).
    assert src.count("!!capability.supports_reasoning_effort") >= 2


def test_no_unconditional_dropdown_claim_for_gated_cards():
    src = _cog_params_source()
    # The legacy unconditional lies must be gone (they printed regardless of the
    # gate). Their exact prior wording:
    assert "route effort through the dropdown above" not in src
    assert "applies through the unified effort dropdown above" not in src


def test_honest_alternative_line_present_when_knob_absent():
    src = _cog_params_source()
    # An honest "no effort control" line exists for the gated-off branch.
    assert "no reasoning-effort control is exposed" in src


# ===========================================================================
# TASK 3 -- Google error-class split (classifier unit; fake bodies, no network)
# ===========================================================================

def _client_error(code: int, status: str, message: str) -> genai_errors.ClientError:
    """Build a real genai ClientError with the given code/status/message."""
    return genai_errors.ClientError(
        code, {"error": {"code": code, "status": status, "message": message}}, None
    )


def test_429_prepay_wallet_gets_billing_message_not_rate_limit():
    exc = _client_error(
        429, "RESOURCE_EXHAUSTED", "Prepayment credits depleted for this project."
    )
    msg = _google_client_error_message(exc)
    low = msg.lower()
    assert "ai studio" in low
    assert "credit" in low
    # Must NOT be framed as a rate limit (it is a billing wallet).
    assert "rate limit" not in low or "not a rate limit" in low


def test_plain_quota_429_does_not_get_wallet_message():
    # MUTANT: a bare RESOURCE_EXHAUSTED quota 429 (no prepay/credit marker) must
    # keep generic transient wording, never the AI-Studio-wallet message.
    exc = _client_error(
        429, "RESOURCE_EXHAUSTED", "Resource has been exhausted (check quota)."
    )
    msg = _google_client_error_message(exc)
    assert "ai studio" not in msg.lower()
    assert "credit" not in msg.lower()


def test_403_service_blocked_names_api_surface_restriction():
    exc = _client_error(
        403,
        "PERMISSION_DENIED",
        "Requests to this API method are blocked: API_KEY_SERVICE_BLOCKED.",
    )
    msg = _google_client_error_message(exc)
    low = msg.lower()
    # Rhymes with the R15 VERTEX_VERIFY_HINT voice: the 'Agent Platform API' vs
    # 'Gemini API' key restriction switch.
    assert "agent platform api" in low
    assert "gemini api" in low
    assert "restrict" in low


def test_plain_403_permission_denied_stays_generic():
    # MUTANT: a 403 without the service-blocked reason is NOT the restriction
    # class -> generic passthrough, not the surface-restriction guidance.
    exc = _client_error(403, "PERMISSION_DENIED", "The caller does not have permission.")
    msg = _google_client_error_message(exc)
    assert "agent platform api" not in msg.lower()


def test_404_model_not_found_surfaces_discontinued_class():
    exc = _client_error(
        404, "NOT_FOUND", "models/gemini-9-ultra is not found for API version v1beta."
    )
    msg = _google_client_error_message(exc)
    low = msg.lower()
    assert "not found" in low
    assert "settings" in low  # re-pick the model in Settings (Sec-15 pt-3)


def test_other_client_error_falls_through_to_raw_message():
    exc = _client_error(400, "INVALID_ARGUMENT", "Invalid JSON payload received.")
    msg = _google_client_error_message(exc)
    # Unclassified 4xx keeps the provider's own string (existing behavior).
    assert "Invalid JSON payload received." in msg


def test_class_messages_never_echo_body_content():
    # The three hand-authored class messages are composed from empirical facts,
    # never from the exception body -> an API key (or any body text) planted in
    # the error can never leak into the surfaced message.
    secret = "AIzaSyFAKEKEY_should_never_surface_1234567890"
    for code, status in [(429, "RESOURCE_EXHAUSTED"), (403, "PERMISSION_DENIED"), (404, "NOT_FOUND")]:
        marker = {
            429: "prepayment credits depleted",
            403: "API_KEY_SERVICE_BLOCKED",
            404: "not found",
        }[code]
        exc = _client_error(code, status, f"{marker} key={secret}")
        assert secret not in _google_client_error_message(exc)


def test_free_credit_quota_429_does_not_get_wallet_message():
    """CQ remediation mutant (2026-07-13): the wallet classifier originally
    matched any lone "credit" substring -- a plausible quota message like
    "free credit quota" would have drawn the billing message. The marker is
    now prepay*/"credits depleted" only; this pins the false-positive out."""
    exc = _client_error(
        429, "RESOURCE_EXHAUSTED",
        "You have exceeded your free credit quota for today.",
    )
    msg = _google_client_error_message(exc)
    assert "ai studio" not in msg.lower()
    assert "billing" not in msg.lower()
