"""Provider-error taxonomy (spec Sec 15 SIGNAL side; addendum R4 + R10-2).

A single PURE classifier that folds a provider HTTP failure into one of a small
set of kinds. It generalizes ``agent_probe``'s 401/403-vs-404 discipline
(:145-182) across every provider so B5 can render an honest badge + re-pick
affordance. B4-ii ships the function + tests ONLY; B5 consumes it.

Kinds:
- ``auth``           -- 401/403: the key was rejected / lacks permission.
- ``wrong_surface``  -- 404 on a LIST/discovery endpoint: the key authenticated
                        but that surface does not enumerate models by API key
                        (e.g. the Vertex publisher GET rejecting an api-key).
- ``model_not_found``-- the provider's model-DISCONTINUED class on a
                        model-specific call, decided by the response BODY.
- ``network``        -- status 0 (connection error / timeout).
- ``other``          -- anything else, INCLUDING a 404 whose body does not match
                        a CONFIRMED model-not-found shape (honest fallback --
                        never a guessed classification, §25 / R10-2).

**§14 / §25 provenance (re-verified 2026-07-11 against current official docs).**
The ``model_not_found`` body shapes are per-provider and were verified where
confirmable; an unconfirmable body honestly falls to ``other``:
- Anthropic: 404 ``"type": "not_found_error"`` -- CONFIRMED at
  https://platform.claude.com/docs/en/api/errors (401 ``authentication_error``,
  403 ``permission_error``).
- OpenAI: 404 with error ``"code": "model_not_found"`` /
  ``"The model ... does not exist"`` -- the long-standing documented shape.
- DeepSeek / xAI: OpenAI-compatible surfaces -- presumed ``model_not_found``;
  the OpenAI substrings cover them, and any divergent body falls to ``other``.
- Google AI-Studio / Vertex: 404 ``NOT_FOUND`` with a ``... is not found ...``
  message -- the generic "not found" substring covers it.
The substring set below is the CONFIRMED union; widen it (citing an observed
body) only when a real provider body is seen that should classify
``model_not_found`` but does not.
"""
from __future__ import annotations

# Substrings that positively identify a provider's model-discontinued class.
# Matched case-insensitively, ONLY on a model-specific-call 404 (never a list
# 404, which is wrong_surface). Kept deliberately small + CONFIRMED.
_MODEL_NOT_FOUND_MARKERS = (
    "not_found_error",   # Anthropic (CONFIRMED)
    "model_not_found",   # OpenAI / DeepSeek / xAI (OpenAI-compatible)
    "does not exist",    # OpenAI message text
    "is not found",      # Google AI-Studio / Vertex message text
)


def _is_list_context(context: str) -> bool:
    """A 404 from a LIST/discovery endpoint is a wrong-surface signal, not a
    model-not-found. The caller tags the endpoint via ``context``."""
    return "list" in (context or "").strip().lower()


def _looks_like_model_not_found(body: str) -> bool:
    low = (body or "").lower()
    return any(marker in low for marker in _MODEL_NOT_FOUND_MARKERS)


def classify_provider_error(status: int, body: str = "", context: str = "") -> str:
    """Classify a provider failure into one taxonomy kind (see module docstring).

    ``status`` -- HTTP status (0 == network error). ``body`` -- the raw response
    text (may be empty when only the status is known, e.g. the detection probe).
    ``context`` -- an endpoint tag; pass something containing ``"list"`` for a
    listing/discovery endpoint so a 404 there is read as ``wrong_surface``.
    """
    if status == 0:
        return "network"
    if status in (401, 403):
        return "auth"
    if status == 404:
        if _is_list_context(context):
            return "wrong_surface"
        if _looks_like_model_not_found(body):
            return "model_not_found"
        return "other"
    return "other"
