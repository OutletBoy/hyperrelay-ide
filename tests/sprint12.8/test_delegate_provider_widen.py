from server.engine_rebuild.model_router import Provider
from server.engine_rebuild.web_search_delegate import delegate_provider_supported


def test_xai_openai_now_supported_delegates():
    # Slice B widens the gate to the two Responses-API providers.
    assert delegate_provider_supported(Provider.XAI) is True
    assert delegate_provider_supported(Provider.OPENAI) is True


def test_slice_a_providers_still_supported():
    # No regression on the Slice-A set.
    assert delegate_provider_supported(Provider.ANTHROPIC) is True
    assert delegate_provider_supported(Provider.GOOGLE) is True
    assert delegate_provider_supported(Provider.VERTEX) is True


def test_deepseek_remains_unsupported_delegate():
    # DeepSeek has no search API -> never a delegate.
    assert delegate_provider_supported(Provider.DEEPSEEK) is False


import pytest
from server.engine_rebuild.agent_capabilities import model_supports_web_search
from server.engine_rebuild.responses_stream_search import _native_search_tools

# Representative Responses-search-capable ids (Q4: re-verify the live id lists
# at build; these are the families the sealed native path already routes).
_CAPABLE_RESPONSES_MODELS = [
    ("grok-4-1-fast-reasoning", Provider.XAI),
    ("gpt-5.1", Provider.OPENAI),
]


@pytest.mark.parametrize("model,provider", _CAPABLE_RESPONSES_MODELS)
def test_gate_pass_implies_native_tools_nonempty(model, provider):
    # If the delegate honest-gate would accept this model, the native-tool
    # predicate MUST agree (no silent-dud toolless request). Structural per
    # ADR-026 single-source; this is the regression guard.
    if model_supports_web_search(model, {"model": model}):
        assert _native_search_tools(model, provider), (
            f"{model}: passed delegate gate but _native_search_tools is empty "
            "-- resolve-gate vs native-tools predicate drifted (model_router)."
        )


def test_capable_model_ids_not_all_vacuous():
    # Anti-coverage-theater (the parametrized guard above is gated behind
    # model_supports_web_search; if BOTH ids drift out of capability at some
    # future Q4, every param no-ops and the test silently proves NOTHING --
    # the section 3.4 regression guard dies quietly). This fails LOUDLY instead,
    # forcing an id refresh.
    assert any(
        model_supports_web_search(m, {"model": m}) for m, _ in _CAPABLE_RESPONSES_MODELS
    ), "All _CAPABLE_RESPONSES_MODELS ids dropped out of capability -- refresh per Q4."
