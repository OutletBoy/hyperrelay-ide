"""
Sprint 12.8a-Probe -- Zero-Token Endpoint Auto-Detection
========================================================
Fires two parallel zero-cost requests to AI Studio's models-listing
endpoint (GET) and Vertex's countTokens endpoint (POST), using the
user-supplied API key.

Endpoint choice rationale:
  - AI Studio: GET /v1beta/models?key=<KEY> -- metadata listing; accepts
    x-goog-api-key query param.  Zero tokens consumed.
  - Vertex AI: POST /v1/publishers/google/models/<bare>:countTokens with
    x-goog-api-key header.  The publisher-model GET endpoint requires
    OAuth/cloud-platform scope (rejects API keys with HTTP 401 even when
    the same key works for :generateContent / :streamGenerateContent),
    so we cannot use it for auth probing.  :countTokens is documented as
    free of charge (no input or output token billing -- pure
    metadata-counting) and shares the same x-goog-api-key auth layer as
    the inference endpoints, so a 200 here proves the key is authorized
    for Vertex inference.

The handler aggregates both status codes, applies the tiebreak rule
(prefer Vertex when both succeed -- $300 GCP trial credit pool
motivator), and returns the recommended surface plus the correctly-
shaped model_id and base_url for the agent record.

This module is NOT a streaming normaliser; it's a one-shot probe.
Lives next to other agent-CRUD routes in server/routes/.
"""
from __future__ import annotations

import asyncio
import json
from typing import Any

import httpx

from server.engine_rebuild import vertex_url
from server.routes.handler_utils import (
    send_json_response,
    send_json_error,
    read_json_body,
)

_AI_STUDIO_MODELS_LIST = (
    "https://generativelanguage.googleapis.com/v1beta/models"
)
# Minimal body for :countTokens -- the endpoint returns the token count
# but bills nothing.  Single-character text minimizes wire payload.
_COUNT_TOKENS_BODY: dict[str, Any] = {
    "contents": [{"role": "user", "parts": [{"text": "k"}]}],
}
# 30.0, NOT 10.0: Vertex :countTokens shows a bimodal ~11s latency tail that a
# 10s cap clips into a false "network error" (the latent twin of the B4
# live-verify defect, 2026-07-11; full measurement note at
# capabilities/detection.py's _TIMEOUT). Do not lower without re-measuring.
_PROBE_TIMEOUT_SECONDS = 30.0

# argonglobal-b fix 3: a saved key (or model) the page named is gone -- said
# plainly, with a reason the page shows in the dialog's error line. The page's
# DIALOG_REASONS list equals this set (tests/test_argonglobal_b_settings.py).
KEY_GONE = "That saved key is gone -- choose another key."
NO_KEY = "This model has no saved key -- choose a key, then save again."
MODEL_GONE = "This model was removed -- close this and open the list again."
DIALOG_REASONS = ("saved_key_gone", "model_gone")


def _bare_model_id(model: str) -> str:
    """Strip any publishers/google/models/ prefix for Vertex URL use."""
    return vertex_url.bare_model_id(model)


async def probe_endpoints(
    api_key: str,
    model: str,
    project: str = "",
) -> dict[str, Any]:
    """Probe both AI Studio and Vertex with the supplied key.

    Returns a dict with:
        ai_studio_status:  HTTP status from AI Studio probe (or 0 on network err)
        vertex_status:     HTTP status from Vertex probe (or 0 on network err)
        recommended:       "vertex" | "ai_studio" | "none"
        resolved_model:    str -- the model_id to save on the agent
                           (publishers/... if Vertex; bare if AI Studio)
        resolved_base_url: str -- the base_url to save (cosmetic; helps future
                           readers understand which surface the agent targets)
        error:             str | None -- human-readable error message when
                           both probes fail
        vertex_project_needed: bool -- argonglobal: the model runs only in a
                           located Google Cloud region and no project was
                           given, so the Vertex side was NOT probed (and
                           ``vertex_note`` says what to add; ``model_display``
                           and ``vertex_location`` name the model and region
                           for the form's in-place ask). AI Studio is
                           still probed: a key that works there serves the
                           model there. A region HyperRelay cannot reach
                           sets ``vertex_note`` only.

    ``project`` is the Google Cloud project paired with this key; the free
    count check goes through the one Vertex URL builder (vertex_url).
    """
    bare_model = _bare_model_id(model)

    ai_studio_url = _AI_STUDIO_MODELS_LIST + "?key=" + api_key
    vertex_headers = {"x-goog-api-key": api_key}
    vertex_note, needed = None, False
    try:
        vertex_count_url = vertex_url.method_url(bare_model, "countTokens", project=project)
    except vertex_url.VertexRouteError as exc:
        vertex_count_url, vertex_note = None, exc.message
        # only a missing project is one the person can add; a region
        # HyperRelay cannot reach is said as it is (argonglobal-b)
        needed = exc.code == "vertex_project_needed"

    async with httpx.AsyncClient(timeout=_PROBE_TIMEOUT_SECONDS) as client:
        tasks = [client.get(ai_studio_url)]
        if vertex_count_url is not None:
            tasks.append(client.post(
                vertex_count_url,
                headers=vertex_headers,
                json=_COUNT_TOKENS_BODY,
            ))
        responses = await asyncio.gather(*tasks, return_exceptions=True)

    ai_status = _status_or_zero(responses[0])
    vertex_status = _status_or_zero(responses[1]) if len(responses) > 1 else 0
    result = _recommend(ai_status, vertex_status, bare_model)
    if vertex_note is not None:
        if needed:
            from server.engine_rebuild import vertex_priority
            row_loc = vertex_url.model_location(bare_model)
            chosen_loc = vertex_priority.chosen_location(bare_model, row_loc) if row_loc else ""
            # argonglobal-b + prioritylane-b B6: the form reads vertex_chosen_location
            result["vertex_project_needed"] = True
            result["model_display"] = vertex_url.model_display(bare_model)
            result["vertex_location"] = row_loc
            result["vertex_chosen_location"] = chosen_loc
        result["vertex_note"] = vertex_note
        if result["recommended"] == "none":
            result["error"] = vertex_note
    return result


def _recommend(ai_status: int, vertex_status: int, bare_model: str) -> dict[str, Any]:
    """The surface to save from the two probe statuses (unchanged rule:
    prefer Vertex when both answer)."""
    ai_ok = ai_status == 200
    if vertex_status == 200:  # tiebreak: prefer Vertex
        return {
            "ai_studio_status": ai_status,
            "vertex_status": vertex_status,
            "recommended": "vertex",
            "resolved_model": f"publishers/google/models/{bare_model}",
            "resolved_base_url": "https://aiplatform.googleapis.com/v1",
            "error": None,
        }
    if ai_ok:
        return {
            "ai_studio_status": ai_status,
            "vertex_status": vertex_status,
            "recommended": "ai_studio",
            "resolved_model": bare_model,
            "resolved_base_url": (
                "https://generativelanguage.googleapis.com/v1beta"
            ),
            "error": None,
        }

    # Both failed -- compose a diagnostic error
    return {
        "ai_studio_status": ai_status,
        "vertex_status": vertex_status,
        "recommended": "none",
        "resolved_model": None,
        "resolved_base_url": None,
        "error": _compose_failure_message(ai_status, vertex_status, bare_model),
    }


def _status_or_zero(resp_or_exc: Any) -> int:
    """Extract status_code from httpx Response; return 0 on network error."""
    if isinstance(resp_or_exc, Exception):
        return 0
    return getattr(resp_or_exc, "status_code", 0)


def _compose_failure_message(
    ai_status: int, vertex_status: int, model: str | None = None,
) -> str:
    """Human-readable diagnostic when neither probe returned 200.

    Distinguishes a KEY rejection (401/403 -- API not enabled or key
    restricted) from a MODEL-not-found (404 -- auth PASSED, the model id is
    wrong for that surface; a key failure is 401/403 per this module's probe
    contract, never 404). Conflating the two previously blamed a known-good
    key for a bad model id (the AI-Studio-403 + Vertex-404 combo).
    """
    parts = []
    if ai_status == 0:
        parts.append("AI Studio: network error")
    else:
        parts.append(f"AI Studio: HTTP {ai_status}")
    if vertex_status == 0:
        parts.append("Vertex AI: network error")
    else:
        parts.append(f"Vertex AI: HTTP {vertex_status}")
    status_line = " | ".join(parts)

    if 404 in (ai_status, vertex_status):
        guidance = (
            f"A 404 means the key AUTHENTICATED but the model '{model}' was "
            "not found on that surface -- check the model id (it may be "
            "AI-Studio-only, a typo, or a preview not on Vertex global). If "
            "your key is Vertex-only, pick a Vertex-available model; if the "
            "model is AI-Studio-only, use an AI Studio (AIza...) key."
        )
    else:
        guidance = (
            "Check that the GCP project has 'Generative Language API' AND/OR "
            "'Vertex AI API' enabled, and that the key's API restrictions allow "
            "at least one of them."
        )

    return "Could not validate this Gemini agent. " + status_line + ". " + guidance


BAD_USE_SAVED = "'use_saved_project' must be true or false."
# The closed set of form-style spellings that mean false (fix round 3 item 4).
_FALSE_WORDS = frozenset({"false", "0"})


def _borrow_saved_project(body: dict) -> bool | None:
    """True when the check may use the project saved with the key (the field
    left out, or true); False for JSON false and "false" / "0"; None -- a
    400 -- for any other value, so a caller is never guessed at."""
    if "use_saved_project" not in body:
        return True
    value = body["use_saved_project"]
    if isinstance(value, bool):
        return value
    if isinstance(value, str) and value.strip().lower() in _FALSE_WORDS:
        return False
    return None


def handle_probe_key_post(handler) -> bool:
    """POST /api/agents/probe-key -- HTTP handler wrapping probe_endpoints."""
    try:
        body = read_json_body(handler)
    except Exception:
        send_json_error(handler, "Invalid JSON body", status=400)
        return True

    if not isinstance(body, dict):
        send_json_error(handler, "Body must be a JSON object", status=400)
        return True

    borrow = _borrow_saved_project(body)
    if borrow is None:
        send_json_error(handler, BAD_USE_SAVED, status=400)
        return True
    api_key = body.get("api_key")
    model = body.get("model")
    from_agent = body.get("from_agent_id")
    key_id = body.get("api_key_id")
    source = None
    saved_project = ""
    gone = None
    if not api_key and isinstance(key_id, str) and key_id:
        # argonglobal-b: the Add a model dialog names a saved key by its id
        # in the key list (settingslift S4); the key never reaches the page.
        from server import api_key_store
        from server.routes.shared_state import state
        manager = state.get_agent_manager(state.relay_dir)
        api_key = api_key_store.raw_for_id(manager, key_id)
        saved_project = api_key_store.project_for_key(manager, key_id) if api_key else ""
        gone = (KEY_GONE, "saved_key_gone")
    elif not api_key and isinstance(from_agent, str) and from_agent:
        # settingslift S4: the legacy form chose a saved key by model; the key
        # never reached the page, so the probe reads it here.
        from server.routes.shared_state import state
        source = state.get_agent_manager(state.relay_dir).get_agent(from_agent)
        api_key = (source or {}).get("api_key") or ""
        gone = (NO_KEY, "saved_key_gone") if source else (MODEL_GONE, "model_gone")
    if gone and (not isinstance(api_key, str) or not api_key):
        send_json_response(handler, {"ok": False, "error": gone[0], "reason": gone[1]}, status=400)
        return True
    if not isinstance(api_key, str) or not api_key:
        send_json_error(handler, "Missing or invalid 'api_key' field", status=400)
        return True
    if not isinstance(model, str) or not model:
        send_json_error(handler, "Missing or invalid 'model' field", status=400)
        return True
    # argonglobal: the project typed on this form, else (a saved key) the
    # project saved with that key; a saved value that is not an id is dropped.
    try:
        project = vertex_url.clean_project(body.get("vertex_project"))
    except vertex_url.VertexRouteError as exc:
        send_json_error(handler, exc.message, status=400)
        return True
    # argonglobal-b: the edit view sends use_saved_project false -- a changed
    # key clears the old project, so its check must not borrow one (read at
    # the top by _borrow_saved_project).
    if not project and saved_project and borrow:
        project = saved_project   # already checked by api_key_store
    if not project and source and borrow:
        try:
            project = vertex_url.clean_project(source.get("vertex_project"))
        except vertex_url.VertexRouteError:
            project = ""

    # Synchronously run the async probe (HTTP handler is sync)
    # The project rides only when there is one (the seam rule of vertex_verify
    # and roster_listing), so a probe with no project calls exactly as before.
    paired = {"project": project} if project else {}
    result = asyncio.run(probe_endpoints(api_key=api_key, model=model, **paired))
    send_json_response(handler, result)
    return True
