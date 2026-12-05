"""Rebuild Engine -- what a failed Chat Completions request becomes.

Moved out of ``openai_stream`` by keypool-a1 (that bridge was past its size
limit, CLAUDE.md sec-9, and the key pool needed its HTTP error to carry the
status, the body and the provider's named wait). ``openai_stream`` re-exports
every name here, so its callers and tests are unchanged.
"""
from __future__ import annotations

from typing import Any

from server.engine_rebuild.key_pool_errors import http_error_fields
from server.engine_rebuild.stream_events import TurnError

_RETRIABLE_HTTP: frozenset[int] = frozenset({408, 409, 425, 429, 500, 502, 503, 504, 529})


# ---------------------------------------------------------------------------
# HTTP error translation
# ---------------------------------------------------------------------------

def _classify_http_failure(status: int, body_snippet: str, headers: Any = None) -> TurnError:
    """Build a typed ``TurnError`` for an HTTP-level failure."""
    retriable = status in _RETRIABLE_HTTP
    if status in (401, 403):
        code = "auth_error"
    elif status == 404:
        code = "not_found"
    elif status == 429:
        code = "rate_limited"
    elif status >= 500:
        code = "server_error"
    else:
        code = "bad_request"
    return TurnError(
        code=code,
        message=f"OpenAI HTTP {status}: {body_snippet[:400]}",
        retriable=retriable,
        **http_error_fields(status, body_snippet, headers),
    )


# ---------------------------------------------------------------------------
# Local-runtime offline message mapping (spec Sec 8)
# ---------------------------------------------------------------------------
# Local runtimes stop when the operator closes them, so a connection-refused /
# timeout on a local-class turn deserves an honest, actionable message instead
# of a raw transport string. Message-mapping ONLY -- the TurnError code and the
# retriable flag are untouched (mirrors google_stream's client-error split).
# Cloud classes keep the raw provider string byte-identical to pre-B6.

_LOCAL_RUNTIME_LABELS: dict[str, str] = {
    "ollama": "Ollama",
    "lmstudio": "LM Studio",
    "openai_compat": "the local endpoint",
}


def _local_connection_error_message(exc: Exception, context: Any) -> str:
    """Map a connection/timeout failure to a runtime-named message for a local
    class; every other context keeps the raw provider string (unchanged).

    The api_key is never read here, so it can never leak into the message -- the
    text is built from the provider class + the agent's base_url alone.
    """
    provider_value = context.model_config.provider.value
    from server.routes.stream_request_parser import KEYLESS_PROVIDERS
    if provider_value not in KEYLESS_PROVIDERS:
        return str(exc)
    runtime = _LOCAL_RUNTIME_LABELS.get(provider_value, "the local endpoint")
    endpoint = context.base_url or "its configured endpoint"
    return (
        f"Can't reach {runtime} at {endpoint} -- is it running? "
        f"Start it and retry."
    )
