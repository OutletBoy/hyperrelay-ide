"""gemini_grounding.py -- Native grounded-generation handler for Gemini.

This module integrates the Rebuild engine's web search dispatch shell
with Google's Gemini grounded-generation API. The handler accepts a
query plus a `ToolContext` and returns a fully populated
`WebSearchResult` envelope, or raises `WebSearchProviderError` when
the upstream request cannot complete.

A single Gemini agent can reach grounded generation through EITHER of two
Google transports, so the handler carries two endpoint routes selected by
``model_router.detect_provider`` on the original (unstripped) model id --
the SAME provider source the capability descriptor and dispatch shell use
(ADR-026 single-source-of-truth). Both routes run the capability gate and
build the request on the BARE model id (the Vertex ``publishers/google/
models/`` prefix stripped), so a Vertex-pathed agent resolves through the
same capability profile (its native_search axis) as a dev-API agent.

GOOGLE route (Generative Language / dev API) -- live-docs contract from
``ai.google.dev/gemini-api/docs/google-search`` (cached 2026-05-02):

* Endpoint: ``POST /v1beta/models/{bare_model}:generateContent`` on
  ``generativelanguage.googleapis.com``.
* Request body: ``contents=[{parts:[{text:<query>}]}]`` and
  ``tools=[{google_search:{}}]`` (snake_case tool key).

VERTEX route (Agent Platform / express API-key mode) -- spec audited and
LIVE-SPIKE-VERIFIED 2026-06-02 (HTTP 200 + groundingMetadata against a
real Vertex agent key):

* Endpoint: ``POST /v1/publishers/google/models/{bare_model}:generateContent``
  on ``aiplatform.googleapis.com`` (mirrors ``vertex_stream``'s host +
  ``x-goog-api-key`` express-auth shape; NO service account / OAuth).
* Request body: ``contents=[{role:"user", parts:[{text:<query>}]}]`` --
  ``role`` is REQUIRED on Vertex (the endpoint 400s without it) -- and
  ``tools=[{googleSearch:{}}]`` (camelCase tool key, DIFFERENT from the
  dev API's ``google_search``).

Both routes share authentication (API key via the ``x-goog-api-key``
request header) and response shape: synthesized text on
``candidates[].content.parts[].text``; citation rows on
``candidates[].groundingMetadata.groundingChunks[]`` with ``web.uri`` /
``web.title``; segment text on ``groundingSupports[].segment.text`` keyed
by ``groundingChunkIndices``.

Field names borrowed from the public API surface (``contents``, ``role``,
``tools``, ``candidates``, ``groundingMetadata``, ``groundingChunks``,
``groundingSupports``, ``google_search``, ``googleSearch``,
``x-goog-api-key``, ``publishers/google/models``) are exempt from
clean-room nomenclature constraints per CLAUDE.md Section 4.5.5 -- they
ARE the contract.

Credential resolution: the handler consults ``ToolContext.api_key``
first (threaded in by the route layer from the user's roster config),
then falls back to ``GEMINI_API_KEY`` and ``GOOGLE_API_KEY`` environment
variables for script or non-route invocations. This ctx-first / env-
fallback order was established in Hotfix-3 (2026-05-02).
"""

from __future__ import annotations

import logging
import os
from typing import Any

import httpx

from server.engine_rebuild.timeout_config import resolve_timeout

from server.engine_rebuild import vertex_url
from server.engine_rebuild.gemini_client_errors import vertex_call_error
from server.engine_rebuild.key_shapes import scrub_key_shapes
from server.engine_rebuild.model_router import Provider, detect_provider
from server.engine_rebuild.provider_field_retry import (
    SEARCH_REFUSAL_WORDS, search_refused, search_through_delegate,
)
from server.engine_rebuild.tool_base import ToolContext
from server.engine_rebuild.tools import stoppable_http
from server.engine_rebuild.tools import web_search as _shell
from server.engine_rebuild.tools.web_search import WebSearchProviderError
from server.engine_rebuild.tools.web_search_result import (
    WebSearchResult,
    WebSearchSource,
)

__all__ = ["gemini_grounding_handler"]

_log = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Configuration constants (values; field-name borrows are §4.5.5 exempt)
# ---------------------------------------------------------------------------

# Generative Language API base (GOOGLE / dev-API route). The bare model id
# is substituted into the ``{bare}:generateContent`` tail before the request
# is issued.
_API_BASE = "https://generativelanguage.googleapis.com/v1beta/models"

# Vertex AI / Agent Platform (VERTEX route): the NON-stream
# ``generateContent`` URL comes from the one Vertex URL builder
# (``vertex_url.method_url``), so a model served only in a located region
# goes to its project's location (argonglobal). Express API-key auth
# (``x-goog-api-key``) -- see module docstring.

# Vertex's ``publishers/google/models/`` path prefix on Vertex-routed Google
# model ids. Stripped before the capability check + request assembly so a
# Vertex agent resolves through the same capability profile + bare model
# id as a dev-API agent. Mirrors ``vertex_url.bare_model_id`` and
# ``agent_capabilities._bare_model_id`` (the established strip precedent);
# kept module-local per the codebase convention of an inline copy over a
# cross-module import for this two-line strip.
_VERTEX_GOOGLE_PREFIX = "publishers/google/models/"

# Granular per-request HTTP timeouts. The READ leg is the genuinely slow one:
# Vertex grounded generation (search + ground + generate) can exceed 30s on a
# cold path (observed live 2026-06-06), so READ is patient. connect/write/pool
# stay tight -- a >10s connect is a real network fault, not grounding latency,
# and should fail fast. Shared by native Gemini web search AND the delegated
# path (both build their client here).
_CONNECT_TIMEOUT: float = 10.0
_WRITE_TIMEOUT: float = 10.0
_POOL_TIMEOUT: float = 10.0

# Capability: whether a model may ground with Google Search is the RESOLVED
# profile's ``native_search`` axis -- the same single source that decides
# whether the web-search tool is offered at all (agent_capabilities.
# model_supports_web_search, ADR-026). A name-prefix list used to decide here
# and missed every new generation (argonrow: Gemini 4 Argon is offered search,
# and the list refused it). A model with no row of its own takes the row it
# continues (ASSUMED) or Google's route fact (ROUTE); when Google refuses the
# grounding for such an id, the refusal is learned and that search runs
# through the person's search delegate (newmodels).

# Sanitised messages surfaced when an upstream failure must be hidden.
# The handler never embeds raw response bodies in the error message;
# operators see a clean negative-state line and the structured logger
# captures the verbose detail for triage.
_AUTH_FAILURE_MESSAGE = (
    "Gemini grounding refused the request "
    "(authentication or permission denied)"
)
_BAD_REQUEST_MESSAGE = (
    "Gemini grounding rejected the request payload as malformed"
)
_SERVICE_UNAVAILABLE_MESSAGE = "Gemini grounding service unavailable"
_SEARCH_LABEL = "Gemini grounding"
_UNPARSEABLE_MESSAGE = (
    "Gemini grounding returned an unparseable response"
)


# ---------------------------------------------------------------------------
# HTTP client factory (test seam)
# ---------------------------------------------------------------------------


def _http_client_factory() -> httpx.Client:
    """Build an `httpx.Client` for a single grounded-generation call.

    Exposed as a module-level callable so tests can monkey-patch it with
    a stub that records request arguments and yields a synthetic
    response. Production callers always receive a freshly configured
    client per invocation -- no shared connection pool, no shared
    cookie jar.
    """
    return httpx.Client(
        timeout=httpx.Timeout(
            connect=_CONNECT_TIMEOUT,
            read=resolve_timeout("web_search_read"),
            write=_WRITE_TIMEOUT,
            pool=_POOL_TIMEOUT,
        )
    )


# ---------------------------------------------------------------------------
# Capability + credential helpers
# ---------------------------------------------------------------------------


def _bare_model_id(model_id: str) -> str:
    """Strip the Vertex ``publishers/google/models/`` prefix; passthrough else.

    Mirrors ``vertex_url.bare_model_id`` and
    ``agent_capabilities._bare_model_id``. A dev-API id (no prefix) passes
    through unchanged, so the call is regression-safe for GOOGLE-route
    agents. ROUTING is untouched: the handler still calls ``detect_provider``
    on the ORIGINAL id to pick the endpoint; this strip feeds only the
    capability gate and request assembly.
    """
    if model_id.startswith(_VERTEX_GOOGLE_PREFIX):
        return model_id[len(_VERTEX_GOOGLE_PREFIX):]
    return model_id


def _resolve_profile(model_id: str):
    """The resolved capability profile for *model_id* (a test seam)."""
    from server.engine_rebuild.capabilities import resolve
    provider = detect_provider(model_id).value
    return resolve(model_id, {"provider": provider, "model": model_id})


def _supports_grounding(model_id: str) -> bool:
    """Return True if ``model_id``'s resolved profile offers native search.

    Read from the ``native_search`` axis and the resolved capability
    family (Google), never from the id (module note above). An empty id resolves to False, which causes the handler to raise
    ``WebSearchProviderError`` before any network activity. A Vertex path
    (``publishers/google/models/...``) resolves as its model, so the bare
    and the full id agree.
    """
    if not model_id:
        return False
    profile = _resolve_profile(model_id)
    # The call goes to Google's endpoint, so only a model Google serves is
    # sent there: a Claude or GPT id with its own native search is not a
    # Gemini grounding model (the family is resolved, not read off the id).
    return profile.capability_family == "google" and bool(profile.native_search)


def _resolve_api_key(ctx: "ToolContext") -> str:
    """Resolve the Gemini API key with ctx-first, env-fallback semantics.

    The route layer threads the per-request api_key onto ToolContext when
    the request is Gemini-targeted. This function honors that thread
    first; if no ctx-supplied key is present, falls back to environment
    variables for deployment scenarios where the engine is invoked
    outside the standard route flow (e.g., script entry points).
    """
    if ctx is not None and getattr(ctx, "api_key", None):
        return str(ctx.api_key)
    for var in ("GEMINI_API_KEY", "GOOGLE_API_KEY"):
        value = os.environ.get(var)
        if value and value.strip():
            return value.strip()
    return ""


# ---------------------------------------------------------------------------
# Response normalisation
# ---------------------------------------------------------------------------


def _build_snippet_index(
    grounding_supports: list[dict[str, Any]],
) -> dict[int, str]:
    """Map each chunk index to the first segment text that references it.

    `groundingSupports[]` carries ``segment.text`` plus
    ``groundingChunkIndices[]`` with 0-based indices into
    ``groundingChunks[]``. The first non-empty segment text whose
    chunk-index list contains a given chunk becomes that chunk's
    snippet; later mentions are ignored to keep snippets concise.
    """
    index: dict[int, str] = {}
    for support in grounding_supports:
        if not isinstance(support, dict):
            continue
        segment = support.get("segment")
        if not isinstance(segment, dict):
            continue
        text = segment.get("text")
        if not isinstance(text, str) or not text.strip():
            continue
        cleaned = text.strip()
        chunk_indices = support.get("groundingChunkIndices") or []
        if not isinstance(chunk_indices, list):
            continue
        for raw_index in chunk_indices:
            if not isinstance(raw_index, int):
                continue
            if raw_index in index:
                continue
            index[raw_index] = cleaned
    return index


def _extract_answer(candidate: dict[str, Any]) -> str | None:
    """Pull the synthesized answer text from a candidate.

    Gemini delivers narrative text on ``content.parts[].text``. The
    handler concatenates every text part with a single space so multi-
    part responses survive intact.
    """
    content = candidate.get("content")
    if not isinstance(content, dict):
        return None
    parts = content.get("parts")
    if not isinstance(parts, list):
        return None
    fragments: list[str] = []
    for part in parts:
        if not isinstance(part, dict):
            continue
        value = part.get("text")
        if isinstance(value, str) and value:
            fragments.append(value)
    if not fragments:
        return None
    return " ".join(fragments).strip() or None


def _extract_sources(candidate: dict[str, Any]) -> list[WebSearchSource]:
    """Convert a candidate's grounding chunks into `WebSearchSource`s.

    Each ``groundingChunks[].web.{uri,title}`` row becomes one source.
    The optional ``snippet`` is filled from the first segment text that
    references the chunk; absence resolves to an empty string. Favicon
    and publish-time fields stay None because Gemini's grounded-search
    response does not surface either.
    """
    metadata = candidate.get("groundingMetadata")
    if not isinstance(metadata, dict):
        return []

    chunks = metadata.get("groundingChunks")
    if not isinstance(chunks, list):
        return []

    supports = metadata.get("groundingSupports") or []
    if not isinstance(supports, list):
        supports = []
    snippet_index = _build_snippet_index(supports)

    sources: list[WebSearchSource] = []
    for position, chunk in enumerate(chunks):
        if not isinstance(chunk, dict):
            continue
        web = chunk.get("web")
        if not isinstance(web, dict):
            continue
        uri = str(web.get("uri", "")).strip()
        title = str(web.get("title", "")).strip()
        if not uri:
            continue
        snippet = snippet_index.get(position, "")
        sources.append(
            WebSearchSource(
                url=uri,
                title=title,
                snippet=snippet,
                favicon_url=None,
                published_iso=None,
            ),
        )
    return sources


def _parse_response_body(body: dict[str, Any]) -> tuple[str | None, list[WebSearchSource]]:
    """Walk the response body and return (answer, sources).

    The first candidate is consulted; Gemini returns one candidate per
    request when ``candidateCount`` is unset, which is the contract for
    this handler. A response without any usable candidate produces
    ``(None, [])``, and the caller surfaces that as a successful
    envelope with empty content -- the model genuinely had nothing to
    add, which is a valid (if unusual) outcome.
    """
    candidates = body.get("candidates")
    if not isinstance(candidates, list) or not candidates:
        return None, []
    candidate = candidates[0]
    if not isinstance(candidate, dict):
        return None, []
    return _extract_answer(candidate), _extract_sources(candidate)


# ---------------------------------------------------------------------------
# Request assembly -- per-route endpoint + body
# ---------------------------------------------------------------------------


def _build_request(
    provider: Provider,
    bare_model_id: str,
    query: str,
    project: str = "",
) -> tuple[str, dict[str, Any]]:
    """Return the ``(endpoint, payload)`` pair for the active route.

    ``provider`` is ``detect_provider`` applied to the ORIGINAL (unstripped)
    model id; ``bare_model_id`` is that id with the Vertex prefix removed.
    ``Provider.VERTEX`` selects the Agent Platform endpoint + the Vertex body
    shape (``role:"user"`` REQUIRED, camelCase ``googleSearch``); every other
    provider -- in practice ``Provider.GOOGLE`` -- selects the unchanged
    Generative Language dev-API endpoint + body (snake_case ``google_search``,
    no ``role`` key). One provider source, two endpoints (ADR-026).
    ``project`` reaches the Vertex URL builder (a located model needs it; it
    raises ``VertexRouteError`` without one, before any call).
    """
    if provider is Provider.VERTEX:
        endpoint = vertex_url.method_url(bare_model_id, "generateContent", project=project)
        payload: dict[str, Any] = {
            "contents": [
                {"role": "user", "parts": [{"text": query}]},
            ],
            "tools": [
                {"googleSearch": {}},
            ],
        }
        return endpoint, payload

    endpoint = f"{_API_BASE}/{bare_model_id}:generateContent"
    payload = {
        "contents": [
            {"parts": [{"text": query}]},
        ],
        "tools": [
            {"google_search": {}},
        ],
    }
    return endpoint, payload


# ---------------------------------------------------------------------------
# Public handler
# ---------------------------------------------------------------------------


def _send_with_retry(ctx: ToolContext, endpoint: str, headers: dict,
                     payload: dict) -> tuple[httpx.Response, int]:
    """POST once, retrying once after a short pause on a timeout or a 5xx
    (websearch S5; dev API and Vertex alike). ``(response, attempts)``."""

    def _send_once():
        with _http_client_factory() as client:
            # stopkill-b: the person's Stop ends the search at once (a Stop is
            # a WebSearchProviderError, never retried).
            return stoppable_http.post(client, getattr(ctx, "cancel", None), endpoint,
                                       stopped=WebSearchProviderError,
                                       headers=headers, json=payload)

    try:
        return _shell.send_with_one_retry(_send_once)
    except httpx.TimeoutException as exc:
        _log.warning("Gemini grounding timed out: %s", exc)
        raise WebSearchProviderError(_shell.timed_out_text(_SEARCH_LABEL)) from exc
    except httpx.HTTPError as exc:
        _log.warning("Gemini grounding transport error: %s", exc)
        raise WebSearchProviderError(_SERVICE_UNAVAILABLE_MESSAGE) from exc


def gemini_grounding_handler(
    query: str,
    ctx: ToolContext,
) -> WebSearchResult:
    """Run a grounded-generation call against Google's Gemini API.

    Parameters
    ----------
    query:
        Free-form question or keyword phrase from the model.
    ctx:
        Active tool execution context. ``ctx.model`` (falling back to
        ``ctx.agent_id``) carries the model identifier; its provider --
        ``Provider.GOOGLE`` vs ``Provider.VERTEX`` per ``detect_provider``
        on the ORIGINAL id -- selects the endpoint route, while its BARE
        form (Vertex prefix stripped) gates support and builds the request.

    Returns
    -------
    WebSearchResult
        Populated envelope: query, optional answer, ordered sources,
        provider tag ``"gemini"`` and the resolved (bare) model identifier.

    Raises
    ------
    WebSearchProviderError
        On every operational failure: missing credentials, unsupported
        model, HTTP non-2xx response, network timeout, or response
        body that cannot be decoded as JSON. The exception's message
        is operator-friendly and never embeds raw upstream content.
    """
    api_key = _resolve_api_key(ctx)
    if not api_key:
        raise WebSearchProviderError("Gemini API key not configured")

    # Provider routing reads the ORIGINAL id (so a Vertex prefix classifies as
    # VERTEX); the capability gate + request read the BARE id. Same single
    # provider source the descriptor + dispatch shell use (ADR-026).
    original_model_id = (getattr(ctx, "model", None) or ctx.agent_id or "").strip()
    bare_model_id = _bare_model_id(original_model_id)
    if not _supports_grounding(bare_model_id):
        raise WebSearchProviderError(
            f"Gemini grounding is not supported for model {original_model_id!r}"
        )

    # argonglobal: a Vertex agent's turn searches on Vertex whatever its model
    # spelling, with the project paired to the ctx's own key -- never to a key
    # read from the environment (a project from the request is not that key's).
    provider = (Provider.VERTEX if getattr(ctx, "vertex_route", False)
                else detect_provider(original_model_id))
    project = (getattr(ctx, "vertex_project", "") or "") if getattr(ctx, "api_key", None) else ""
    try:
        endpoint, payload = _build_request(provider, bare_model_id, query, project)
    except vertex_url.VertexRouteError as exc:
        raise WebSearchProviderError(exc.message) from None
    headers = {
        "x-goog-api-key": api_key,
        "Content-Type": "application/json",
    }
    if provider is Provider.VERTEX:
        try:
            from types import SimpleNamespace
            from server.engine_rebuild import vertex_priority
            headers.update(vertex_priority.request_headers(SimpleNamespace(
                model_config=SimpleNamespace(provider=Provider.VERTEX, model_id=bare_model_id),
                session_id=f"grounding:{getattr(ctx, 'session_id', '') or bare_model_id}",
            )))
        except Exception:  # noqa: BLE001 -- broken helper never blocks search
            pass

    response, attempts = _send_with_retry(ctx, endpoint, headers, payload)

    status = response.status_code
    # newmodels: grounding refused for a model that has it only by ASSUMED or
    # ROUTE is learned off -- under the id the dispatch shell reads AND the
    # bare and Vertex spellings this gate reads -- and this search runs
    # through the delegate; every other error is unchanged.
    if search_refused(original_model_id, response, SEARCH_REFUSAL_WORDS["google"],
                      (bare_model_id, _VERTEX_GOOGLE_PREFIX + bare_model_id)):
        _log.warning("Gemini grounding refused for model %r; learned, delegating",
                     original_model_id)
        return search_through_delegate(query, ctx, original_model_id, _SEARCH_LABEL)
    if provider == Provider.VERTEX and status >= 400:
        # argonglobal (CQ 4): the bridge's own plain words, naming the project
        # and region the URL tried; the raw body goes to the log only.
        _log.warning("Gemini grounding Vertex error (status=%s): %s", status,
                     scrub_key_shapes(response.text[:2000], "[key removed]"))
        message = vertex_call_error(
            status, response.text, endpoint=endpoint, model_id=original_model_id,
            project_set=bool(project)).message
        if status >= 500:
            message = _shell.unavailable_text(message, status, attempts)
        raise WebSearchProviderError(message)
    if status in (401, 403):
        _log.warning("Gemini grounding auth failure (status=%s): %s", status, response.text[:2000])
        raise WebSearchProviderError(_AUTH_FAILURE_MESSAGE)
    if 400 <= status < 500:
        _log.warning("Gemini grounding client error (status=%s): %s", status, response.text[:2000])
        raise WebSearchProviderError(_BAD_REQUEST_MESSAGE)
    if status >= 500:
        _log.warning("Gemini grounding server error (status=%s): %s", status, response.text[:2000])
        raise WebSearchProviderError(
            _shell.unavailable_text(_SERVICE_UNAVAILABLE_MESSAGE, status, attempts)
        )

    try:
        body = response.json()
    except ValueError as exc:
        _log.warning("Gemini grounding returned non-JSON body: %s", exc)
        raise WebSearchProviderError(_UNPARSEABLE_MESSAGE) from exc

    if not isinstance(body, dict):
        _log.warning(
            "Gemini grounding returned a non-object root: %r",
            type(body).__name__,
        )
        raise WebSearchProviderError(_UNPARSEABLE_MESSAGE)

    answer, sources = _parse_response_body(body)

    return WebSearchResult(
        query=query,
        answer=answer,
        sources=sources,
        provider="gemini",
        model_id=bare_model_id,
    )


# Registration into `_PROVIDER_HANDLERS` happens in `tools/web_search.py`
# at module-import time so the dispatch shell observes the handler from
# the moment the tool is imported anywhere in the engine.
