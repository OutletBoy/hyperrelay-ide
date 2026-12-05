"""Sprint 12.8a-Probe -- zero-token endpoint probe tests."""
from __future__ import annotations

import json
from unittest.mock import AsyncMock, MagicMock, patch

import pytest


@pytest.mark.asyncio
async def test_probe_both_succeed_recommends_vertex():
    """Both endpoints return 200 -> tiebreak prefers Vertex.

    Vertex drains the $300 GCP trial credit pool which is the operational
    reason Sprint 12.8a exists; when both surfaces accept the key, prefer
    the one with the explicit billing path.
    """
    from server.routes.agent_probe import probe_endpoints

    api_key = "AIzaSyTEST_DUAL_ENABLED_KEY"
    model = "gemini-3-flash-preview"

    with patch("server.routes.agent_probe.httpx.AsyncClient") as mock_client:
        _wire_dual_response(mock_client, ai_studio_status=200, vertex_status=200)
        result = await probe_endpoints(api_key=api_key, model=model)

    assert result["ai_studio_status"] == 200
    assert result["vertex_status"] == 200
    assert result["recommended"] == "vertex"
    assert result["resolved_model"] == "publishers/google/models/gemini-3-flash-preview"
    assert result["resolved_base_url"] == "https://aiplatform.googleapis.com/v1"
    assert result["error"] is None


@pytest.mark.asyncio
async def test_probe_vertex_404_recommends_ai_studio():
    """Vertex returns 404 (model not on Vertex yet) -> recommend AI Studio.

    This is the realistic case for Gemini 3 family preview models when they
    ship to AI Studio before Vertex. The probe correctly falls back to AI
    Studio for that specific model+key combo.
    """
    from server.routes.agent_probe import probe_endpoints

    api_key = "AIzaSyTEST_AI_STUDIO_ONLY"
    model = "gemini-3-flash-preview"

    with patch("server.routes.agent_probe.httpx.AsyncClient") as mock_client:
        _wire_dual_response(mock_client, ai_studio_status=200, vertex_status=404)
        result = await probe_endpoints(api_key=api_key, model=model)

    assert result["ai_studio_status"] == 200
    assert result["vertex_status"] == 404
    assert result["recommended"] == "ai_studio"
    assert result["resolved_model"] == "gemini-3-flash-preview"
    assert result["resolved_base_url"] == (
        "https://generativelanguage.googleapis.com/v1beta"
    )
    assert result["error"] is None


@pytest.mark.asyncio
async def test_probe_ai_studio_403_recommends_vertex():
    """AI Studio returns 403 (key blocked / not enabled) -> Vertex still works.

    This is the LA's 2026-05-22 production scenario: rotated AQ.Ab8RN6...
    key had Generative Language API blocked but Vertex AI API enabled.
    Probe correctly routes to Vertex with the prefixed model_id.
    """
    from server.routes.agent_probe import probe_endpoints

    api_key = "AQ.Ab8RN6TEST_VERTEX_ONLY"
    model = "gemini-3-flash-preview"

    with patch("server.routes.agent_probe.httpx.AsyncClient") as mock_client:
        _wire_dual_response(mock_client, ai_studio_status=403, vertex_status=200)
        result = await probe_endpoints(api_key=api_key, model=model)

    assert result["ai_studio_status"] == 403
    assert result["vertex_status"] == 200
    assert result["recommended"] == "vertex"
    assert result["resolved_model"] == "publishers/google/models/gemini-3-flash-preview"
    assert result["resolved_base_url"] == "https://aiplatform.googleapis.com/v1"
    assert result["error"] is None


@pytest.mark.asyncio
async def test_probe_both_fail_returns_none_with_diagnostic_error():
    """Both endpoints reject -> recommended='none' + actionable error string.

    Surfaces the GCP-side root cause to the user so they know to enable
    the API or fix the key's restrictions, not 'something went wrong'.
    """
    from server.routes.agent_probe import probe_endpoints

    api_key = "AIzaSyINVALID_OR_FULLY_BLOCKED"
    model = "gemini-3-flash-preview"

    with patch("server.routes.agent_probe.httpx.AsyncClient") as mock_client:
        _wire_dual_response(mock_client, ai_studio_status=403, vertex_status=403)
        result = await probe_endpoints(api_key=api_key, model=model)

    assert result["ai_studio_status"] == 403
    assert result["vertex_status"] == 403
    assert result["recommended"] == "none"
    assert result["resolved_model"] is None
    assert result["resolved_base_url"] is None
    assert isinstance(result["error"], str)
    assert "AI Studio: HTTP 403" in result["error"]
    assert "Vertex AI: HTTP 403" in result["error"]
    assert "GCP" in result["error"] or "Cloud" in result["error"]


@pytest.mark.asyncio
async def test_probe_403_plus_404_blames_model_not_key():
    """AI-Studio 403 (Vertex-only key) + Vertex 404 (model-not-found) must blame
    the MODEL id, NOT the key. A 404 = auth passed but the model is not on that
    surface; the old message said 'rejected by both Google endpoints', which
    misled an operator into re-using a known-good key (2026-06-06 onboarding
    misdiagnosis). Regression tripwire.
    """
    from server.routes.agent_probe import probe_endpoints

    api_key = "AIza_VERTEX_ONLY_GOOD_KEY"
    model = "gemini-not-on-vertex-global"

    with patch("server.routes.agent_probe.httpx.AsyncClient") as mock_client:
        _wire_dual_response(mock_client, ai_studio_status=403, vertex_status=404)
        result = await probe_endpoints(api_key=api_key, model=model)

    assert result["recommended"] == "none"
    err = result["error"]
    assert model in err                           # the offending model id is named
    assert "404" in err
    assert "not found" in err.lower()             # framed as model-not-found
    assert "authenticated" in err.lower()         # the key is NOT blamed for the 404
    assert "rejected by both" not in err.lower()  # the misleading old text is gone


@pytest.mark.asyncio
async def test_probe_network_error_on_vertex_falls_back_to_ai_studio():
    """Vertex leg raises httpx exception -> probe still uses AI Studio result.

    Resilience: a transient outage on aiplatform.googleapis.com should
    not block the user from adding an agent if AI Studio is reachable
    and the key is valid there. The probe gathers both legs with
    return_exceptions=True; the exception leg becomes status=0 and is
    treated as 'not available' (not 200).
    """
    from server.routes.agent_probe import probe_endpoints

    api_key = "AIzaSyTEST_RESILIENT"
    model = "gemini-3-flash-preview"

    async def _dispatch(url: str, **kwargs):
        if "generativelanguage.googleapis.com" in url:
            resp = MagicMock()
            resp.status_code = 200
            return resp
        elif "aiplatform.googleapis.com" in url:
            import httpx
            raise httpx.ConnectTimeout("Vertex unreachable")
        raise AssertionError(f"unexpected URL: {url}")

    with patch("server.routes.agent_probe.httpx.AsyncClient") as mock_client:
        instance = mock_client.return_value
        instance.__aenter__ = AsyncMock(return_value=instance)
        instance.__aexit__ = AsyncMock(return_value=None)
        instance.get = AsyncMock(side_effect=_dispatch)
        instance.post = AsyncMock(side_effect=_dispatch)
        result = await probe_endpoints(api_key=api_key, model=model)

    assert result["ai_studio_status"] == 200
    assert result["vertex_status"] == 0  # network error becomes 0
    assert result["recommended"] == "ai_studio"


def test_probe_handler_rejects_missing_api_key():
    """POST handler validates body shape; missing api_key -> 400."""
    from server.routes.agent_probe import handle_probe_key_post

    mock_handler = _make_mock_handler(body={"model": "gemini-3-flash-preview"})
    result = handle_probe_key_post(mock_handler)

    assert result is True  # handler reports it handled the request
    _assert_json_error(mock_handler, status=400, contains="api_key")


def test_probe_handler_rejects_missing_model():
    """POST handler validates body shape; missing model -> 400."""
    from server.routes.agent_probe import handle_probe_key_post

    mock_handler = _make_mock_handler(body={"api_key": "AIzaSyTEST"})
    result = handle_probe_key_post(mock_handler)

    assert result is True
    _assert_json_error(mock_handler, status=400, contains="model")


def _make_mock_handler(body: dict) -> MagicMock:
    """Mock an HTTPServer handler with a JSON body and a send_response recorder."""
    body_bytes = json.dumps(body).encode("utf-8")
    handler = MagicMock()
    handler.rfile = MagicMock()
    handler.rfile.read = MagicMock(return_value=body_bytes)
    # handler_utils.read_json_body calls handler.headers.get("Content-Length", 0)
    handler.headers = MagicMock()
    handler.headers.get = MagicMock(return_value=str(len(body_bytes)))
    handler.wfile = MagicMock()
    handler._sent = []

    def _send_response(status):
        handler._sent.append({"status": status})

    handler.send_response = _send_response
    return handler


def _assert_json_error(handler, status: int, contains: str):
    """Verify handler sent a JSON error response with the expected status."""
    sent_status = handler._sent[-1]["status"] if handler._sent else None
    assert sent_status == status, f"expected status {status}, got {sent_status}"
    # Verify the error field name was mentioned in the written JSON payload
    written_calls = handler.wfile.write.call_args_list
    if written_calls:
        written_bytes = written_calls[-1][0][0]
        written_str = written_bytes.decode("utf-8") if isinstance(written_bytes, bytes) else str(written_bytes)
        assert contains in written_str, (
            f"expected '{contains}' in error payload, got: {written_str}"
        )


def _wire_dual_response(mock_client, ai_studio_status: int, vertex_status: int):
    """Mock httpx.AsyncClient to return distinct statuses per URL.

    The probe fires AI Studio (GET) + Vertex :countTokens (POST) in parallel;
    the mock dispatches on URL prefix to return the configured status for
    each endpoint.  Same dispatcher function is assigned to both ``.get``
    and ``.post`` on the mocked AsyncClient instance.
    """
    async def _dispatch(url: str, **kwargs):
        resp = MagicMock()
        if "generativelanguage.googleapis.com" in url:
            resp.status_code = ai_studio_status
        elif "aiplatform.googleapis.com" in url:
            resp.status_code = vertex_status
        else:
            raise AssertionError(f"unexpected URL in probe: {url}")
        return resp

    instance = mock_client.return_value
    instance.__aenter__ = AsyncMock(return_value=instance)
    instance.__aexit__ = AsyncMock(return_value=None)
    instance.get = AsyncMock(side_effect=_dispatch)
    instance.post = AsyncMock(side_effect=_dispatch)
