"""Rebuild Engine -- Responses-API provider adapter + HTTP error translation.

Extracted from ``responses_stream`` (opus55bridge D7 / modelsense, sec-9: the
bridge must not grow past its size) and re-exported there, so
``responses_stream._resolve_base_url`` and the other names keep working. One
module = where a Responses request goes and what a non-2xx answer becomes.
"""
from __future__ import annotations

import logging

from server.engine_rebuild.model_router import Provider
from server.engine_rebuild.key_pool_errors import http_error_fields
from server.engine_rebuild.stream_events import TurnError

# The bridge's logger name, so its warnings read and filter as before the move.
_log = logging.getLogger("server.engine_rebuild.responses_stream")

_RETRIABLE_STATUS: frozenset[int] = frozenset({429, 500, 502, 503, 504, 529})

# Provider -> Responses base URL adapter (spec Sec 3.2 boundary). Slice 2 adds
# OpenAI (api.openai.com/v1) for gpt-5.x / gpt-4.1 native search.
_PROVIDER_BASE_URLS: dict[Provider, str] = {
    Provider.XAI: "https://api.x.ai/v1",
    Provider.OPENAI: "https://api.openai.com/v1",
}


# ---------------------------------------------------------------------------
# Provider adapter + error translation
# ---------------------------------------------------------------------------

def _resolve_base_url(provider: Provider, agent_base_url: str = "") -> str:
    """Resolve the Responses base URL: agent override first (B0 -- the field is
    live plumbing now), else the static provider table (spec Sec 3.2 adapter).

    A provider with no table entry and no override is a guarded
    impossibility, surfaced as an honest non-retriable error -- never a
    silent fallback (spec Sec 4). OpenAI now routes every model here;
    the override is how an Azure v1 base reaches this same bridge.
    """
    if agent_base_url:
        return agent_base_url
    base_url = _PROVIDER_BASE_URLS.get(provider)
    if base_url is None:
        raise TurnError(
            code="unsupported_responses_provider",
            message=(
                f"No Responses base_url adapter for provider '{provider.value}' "
                f"-- only xAI and OpenAI (web-search-capable) are wired"
            ),
            retriable=False,
        )
    return base_url


def _raise_http_error(status: int, body_snippet: str, headers=None) -> None:
    """Convert a non-2xx Responses HTTP status into a typed ``TurnError``.

    The upstream error body (truncated) is BOTH logged AND carried in the
    ``TurnError`` message. Spec Sec 4 + the 5a36445 Gemini-grounding lesson:
    never collapse distinct failures into a body-less generic label -- that
    defect hid an AQ.-key 403 for two test rounds.
    """
    retriable = status in _RETRIABLE_STATUS
    if status in (401, 403):
        code = "auth_error"
    elif status == 429:
        code = "rate_limited"
    elif status >= 500:
        code = "server_error"
    else:
        code = "bad_request"
    _log.warning("Responses HTTP %d upstream error body: %s", status, body_snippet[:400])
    raise TurnError(
        code=code,
        message=f"Responses HTTP {status}: {body_snippet[:400]}",
        retriable=retriable,
        **http_error_fields(status, body_snippet, headers),
    )
