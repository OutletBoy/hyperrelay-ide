"""anthropic_native_search.py -- Anthropic Messages API web_search handler.

Fulfils the Rebuild engine's web search dispatch contract for sessions
whose active agent resolves to the Anthropic provider key. The handler
issues a single Messages API call to the official Claude endpoint with
the ``web_search`` server tool enabled, walks the returned content-block
array to glue together the assistant's prose and harvest citation rows,
and projects the outcome onto the provider-agnostic
``WebSearchResult`` envelope.

Live-docs contract (cached 2026-05-02 06:15 UTC from
``platform.claude.com/docs/en/docs/agents-and-tools/tool-use/web-search-tool``):

* Endpoint: ``POST https://api.anthropic.com/v1/messages``.
* Headers: ``x-api-key`` (credential), ``anthropic-version`` (API
  contract date), ``content-type: application/json``.
* Request body fields: ``model``, ``max_tokens``, ``messages``,
  ``tools`` -- where ``tools`` carries
  ``{"type": "web_search_20250305", "name": "web_search"}`` to opt in
  to the server-side search capability.
* Response: a Messages object whose ``content`` array interleaves
  ``text`` blocks (assistant prose, optionally annotated with a
  ``citations`` array of ``web_search_result_location`` rows),
  ``server_tool_use`` blocks (the search invocation metadata), and
  ``web_search_tool_result`` blocks (the raw search results).

Field names borrowed from the public Messages API surface
(``model``, ``max_tokens``, ``messages``, ``role``, ``content``,
``tools``, ``type``, ``name``, ``text``, ``citations``, ``url``,
``title``, ``cited_text``, ``web_search_result_location``,
``server_tool_use``, ``web_search_tool_result``,
``web_search_tool_result_error``, ``error_code``, ``x-api-key``,
``anthropic-version``) are exempt from clean-room nomenclature
constraints under CLAUDE.md Section 4.5.5 -- they ARE the contract.

Credential resolution mirrors the engine's ctx-first, env-fallback
discipline established in Hotfix-3 (2026-05-02): ``ToolContext.api_key``
populated by the route layer wins over any ``ANTHROPIC_API_KEY`` value
in the process environment, and a whitespace-only ctx value falls
through to the env lookup so an empty thread cannot mask a usable
ambient credential.
"""

from __future__ import annotations

import logging
import os
from typing import Any

import httpx

from server.engine_rebuild.provider_field_retry import (
    SEARCH_REFUSAL_WORDS, search_refused, search_through_delegate,
)
from server.engine_rebuild.timeout_config import resolve_timeout
from server.engine_rebuild.tool_base import ToolContext
from server.engine_rebuild.tools import stoppable_http
from server.engine_rebuild.tools import web_search as _shell
from server.engine_rebuild.tools.web_search import WebSearchProviderError
from server.engine_rebuild.tools.web_search_result import (
    WebSearchResult,
    WebSearchSource,
)

__all__ = ["anthropic_native_search"]

_log = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Constants pinned to the live-docs contract
# ---------------------------------------------------------------------------

# Messages API endpoint. Web search runs server-side on Anthropic's
# infrastructure; we never call a separate search service.
_MESSAGES_ENDPOINT = "https://api.anthropic.com/v1/messages"

# Required version pin per live docs. The Messages API rejects requests
# without this header. Bump the value in the same task that adopts a
# newer API surface; never let it drift unannounced.
_API_VERSION = "2023-06-01"

# Server-tool entry. Type string is the public-API contract identifier
# (Section 4.5.5 exempt); name field is similarly fixed by the API.
_WEB_SEARCH_TOOL_TYPE = "web_search_20250305"
_WEB_SEARCH_TOOL_NAME = "web_search"


def _build_search_tool_spec(domains: dict[str, list[str]] | None = None) -> dict[str, Any]:
    """The web_search_20250305 server-tool spec (ADR-027 always-on).

    Web search is capability-gated; the per-agent max_uses cap is removed, so
    Anthropic uses its own provider default. *domains* carries the call's
    ``allowed_domains`` OR ``blocked_domains`` list (the shell refuses both at
    once, as the API does); each is passed through verbatim.
    """
    spec: dict[str, Any] = {"type": _WEB_SEARCH_TOOL_TYPE, "name": _WEB_SEARCH_TOOL_NAME}
    for field in ("allowed_domains", "blocked_domains"):
        values = (domains or {}).get(field)
        if values:
            spec[field] = list(values)
    return spec

# Output ceiling for the assistant turn. Anthropic charges per token
# generated; this cap keeps a runaway response from over-billing the
# operator. The model rarely needs more than a few hundred output
# tokens to summarise a search round.
_MAX_OUTPUT_TOKENS = 2048

# Granular per-request timeouts (websearch S5). The READ leg -- waiting for
# a grounded search to come back, several hops on Anthropic's side -- is the
# person's "Web search results" setting (``web_search_read``), read at call
# time, the same setting Gemini grounding reads. connect/write/pool stay
# tight: a 10 s connect is a network fault, not search latency.
_CONNECT_TIMEOUT: float = 10.0
_WRITE_TIMEOUT: float = 10.0
_POOL_TIMEOUT: float = 10.0

# Which Claude models may search is the RESOLVED capability profile's
# ``native_search`` axis, never a list of names here (CLAUDE.md sec-4.6): a
# model's own row decides; an id with no row of its own takes the row it
# continues (ASSUMED) or Anthropic's route fact (ROUTE, capabilities/
# route_facts.json), so a new Claude model searches on day one. When Anthropic
# refuses the search for such an id, the refusal is learned (LEARNED) and that
# search runs through the person's search delegate (_post_search, newmodels).

# Operator-friendly diagnostic strings. None of these messages embed
# raw upstream content; the structured logger captures the verbose
# detail for triage so the model-visible surface stays clean.
_NO_CREDENTIAL_TEXT = "Anthropic API key not configured"
_BLANK_QUERY_TEXT = "Anthropic web search requires a non-empty query"
_AUTH_REJECTED_TEXT = (
    "Anthropic web search refused the request "
    "(authentication or permission denied)"
)
_RATE_LIMIT_TEXT = "Anthropic web search hit a rate limit"
_CLIENT_REJECTED_TEXT = (
    "Anthropic web search rejected the request payload as malformed"
)
_UPSTREAM_DOWN_TEXT = "Anthropic web search service unavailable"
_SEARCH_LABEL = "Anthropic web search"
_UNDECODABLE_TEXT = "Anthropic web search returned an undecodable response"
_TOOL_REPORTED_FAILURE_TEXT = "Anthropic web search tool reported a failure"


# ---------------------------------------------------------------------------
# HTTP session factory (test seam)
# ---------------------------------------------------------------------------


def _open_http_session() -> httpx.Client:
    """Return a fresh ``httpx.Client`` for one Messages request.

    Tests reach the network seam by replacing this factory with a stub
    that records request arguments and yields a synthetic response.
    Production callers always receive a per-call client so connection
    state never escapes a single invocation.
    """
    return httpx.Client(timeout=httpx.Timeout(
        connect=_CONNECT_TIMEOUT,
        read=resolve_timeout("web_search_read"),
        write=_WRITE_TIMEOUT,
        pool=_POOL_TIMEOUT,
    ))


# ---------------------------------------------------------------------------
# Capability + credential resolution
# ---------------------------------------------------------------------------


def _resolve_profile(model_id: str):
    """The resolved capability profile for *model_id* (a test seam)."""
    from server.engine_rebuild.capabilities import resolve
    return resolve(model_id, {"provider": "anthropic", "model": model_id})


def _model_is_capable(model_id: str) -> bool:
    """Whether ``model_id`` may run Anthropic's server-side web search.

    Read from the resolved profile, never from the id: the model must be in
    the anthropic capability family, be routed to Anthropic itself (a Claude
    id served on Vertex has no Anthropic-key route here), and carry
    ``native_search`` -- from its own manifest row, an ASSUMED predecessor
    row, or Anthropic's ROUTE fact, unless a LEARNED provider refusal has
    turned ``native_search`` off. Empty, non-Anthropic, Vertex-routed,
    learned-refused or unresolvable ids are False, raising
    ``WebSearchProviderError`` before any network hop.
    """
    if not model_id or not isinstance(model_id, str):
        return False
    try:
        profile = _resolve_profile(model_id)
    except Exception:
        _log.warning("Anthropic web search: capability resolve failed", exc_info=True)
        return False
    return (
        profile.capability_family == "anthropic"
        and profile.routing_provider == "anthropic"
        and bool(profile.native_search)
    )


def _resolve_api_key(ctx: ToolContext | None) -> str:
    """Recover the Anthropic credential, honouring ctx first, env second.

    The route layer populates ``ToolContext.api_key`` from the user's
    roster configuration on every Anthropic-targeted dispatch. This
    accessor honours that thread first, then consults
    ``ANTHROPIC_API_KEY`` in the process environment as a fallback for
    script-mode or non-route invocations. A whitespace-only ctx value
    falls through so an empty thread does not eclipse a usable ambient
    credential.
    """
    if ctx is not None:
        candidate = getattr(ctx, "api_key", None)
        if candidate:
            stripped = str(candidate).strip()
            if stripped:
                return stripped
    ambient = os.environ.get("ANTHROPIC_API_KEY")
    if ambient and ambient.strip():
        return ambient.strip()
    return ""


# ---------------------------------------------------------------------------
# Response normalisation
# ---------------------------------------------------------------------------


def _harvest_text_fragments(content_blocks: list[Any]) -> list[str]:
    """Pull every ``text`` block's body into an ordered fragment list."""
    fragments: list[str] = []
    for block in content_blocks:
        if not isinstance(block, dict):
            continue
        if block.get("type") != "text":
            continue
        body = block.get("text")
        if isinstance(body, str) and body:
            fragments.append(body)
    return fragments


def _harvest_citation_rows(content_blocks: list[Any]) -> list[dict[str, Any]]:
    """Collect every ``web_search_result_location`` citation in document order.

    Citations live on the ``citations`` array attached to ``text``
    blocks. The same source URL can appear in multiple text blocks; we
    let the upstream order win and de-duplicate downstream so the model's
    own emphasis ranking is preserved.
    """
    rows: list[dict[str, Any]] = []
    for block in content_blocks:
        if not isinstance(block, dict):
            continue
        if block.get("type") != "text":
            continue
        annotations = block.get("citations")
        if not isinstance(annotations, list):
            continue
        for entry in annotations:
            if not isinstance(entry, dict):
                continue
            if entry.get("type") != "web_search_result_location":
                continue
            rows.append(entry)
    return rows


def _harvest_raw_search_results(content_blocks: list[Any]) -> list[dict[str, Any]]:
    """Collect raw ``web_search_result`` rows from ``web_search_tool_result``
    blocks.

    Acts as a fallback when the assistant produced no annotated ``text``
    blocks: the search ran successfully but the turn ended before the
    model synthesized a citation-bearing response. Each raw row carries
    a ``url``, ``title``, and ``page_age`` -- a usable, if minimal,
    source surface that beats throwing the search away entirely.
    """
    raw: list[dict[str, Any]] = []
    for block in content_blocks:
        if not isinstance(block, dict):
            continue
        if block.get("type") != "web_search_tool_result":
            continue
        inner = block.get("content")
        if not isinstance(inner, list):
            continue
        for entry in inner:
            if not isinstance(entry, dict):
                continue
            if entry.get("type") != "web_search_result":
                continue
            raw.append(entry)
    return raw


def _flag_tool_result_error(content_blocks: list[Any]) -> str | None:
    """Return the ``error_code`` carried by a search-result error block.

    The Messages API surfaces a tool-side failure as an HTTP 200 with a
    ``web_search_tool_result`` whose nested ``content`` is an object of
    type ``web_search_tool_result_error``. The handler treats this as
    an operational failure and lets the caller see the canonical
    "tool reported a failure" message.
    """
    for block in content_blocks:
        if not isinstance(block, dict):
            continue
        if block.get("type") != "web_search_tool_result":
            continue
        inner = block.get("content")
        if not isinstance(inner, dict):
            continue
        if inner.get("type") != "web_search_tool_result_error":
            continue
        code = inner.get("error_code")
        if isinstance(code, str) and code:
            return code
        return "unknown"
    return None


def _join_answer(fragments: list[str]) -> str | None:
    """Glue assistant prose fragments into a single answer string.

    Returns ``None`` when no usable text was produced, which signals to
    the dispatch shell that the model emitted citations only or returned
    a search-only response.
    """
    if not fragments:
        return None
    glued = " ".join(fragments).strip()
    return glued or None


def _project_sources(citation_rows: list[dict[str, Any]]) -> list[WebSearchSource]:
    """Transform citation dicts into WebSearchSource entries.

    A citation is identified by its URL; if the same URL appears more
    than once, the first occurrence's title and cited_text win and
    later duplicates are dropped. The dedupe order preserves the
    model's own emphasis ranking.
    """
    seen: set[str] = set()
    projected: list[WebSearchSource] = []
    for row in citation_rows:
        link = str(row.get("url", "")).strip()
        if not link or link in seen:
            continue
        seen.add(link)
        heading = str(row.get("title", "")).strip()
        excerpt = str(row.get("cited_text", "")).strip()
        projected.append(
            WebSearchSource(
                url=link,
                title=heading,
                snippet=excerpt,
                favicon_url=None,
                published_iso=None,
            ),
        )
    return projected


def _project_sources_from_raw_results(
    raw_rows: list[dict[str, Any]],
) -> list[WebSearchSource]:
    """Transform raw ``web_search_result`` rows into WebSearchSource entries.

    Used as a fallback when the model produced no annotated ``text``
    blocks. Raw rows carry only ``url``, ``title``, and ``page_age``
    (no ``cited_text``), so the resulting source's ``snippet`` is the
    empty string.
    """
    seen: set[str] = set()
    projected: list[WebSearchSource] = []
    for row in raw_rows:
        link = str(row.get("url", "")).strip()
        if not link or link in seen:
            continue
        seen.add(link)
        heading = str(row.get("title", "")).strip()
        projected.append(
            WebSearchSource(
                url=link,
                title=heading,
                snippet="",
                favicon_url=None,
                published_iso=None,
            ),
        )
    return projected


# ---------------------------------------------------------------------------
# Public handler
# ---------------------------------------------------------------------------


def _post_search(ctx: ToolContext, headers: dict, body: dict) -> Any:
    """POST the request (one retry on a timeout or a 5xx, websearch S5) and map
    every non-2xx status to its operator-facing error. Returns the 2xx response,
    or None when Anthropic refused its search for a model that has it only by
    ASSUMED or ROUTE (learned; the caller then searches through the delegate)."""

    def _send_once():
        with _open_http_session() as session:
            # stopkill-b: the person's Stop ends the search at once (a Stop is
            # a WebSearchProviderError, never retried).
            return stoppable_http.post(
                session, getattr(ctx, "cancel", None), _MESSAGES_ENDPOINT,
                stopped=WebSearchProviderError,
                headers=headers,
                json=body,
            )

    try:
        api_response, attempts = _shell.send_with_one_retry(_send_once)
    except httpx.TimeoutException as deadline_exc:
        _log.warning("Anthropic web search exceeded deadline: %s", deadline_exc)
        raise WebSearchProviderError(_shell.timed_out_text(_SEARCH_LABEL)) from deadline_exc
    except httpx.HTTPError as transport_exc:
        _log.warning("Anthropic web search transport error: %s", transport_exc)
        raise WebSearchProviderError(_UPSTREAM_DOWN_TEXT) from transport_exc

    status = api_response.status_code
    if status in (401, 403):
        _log.warning("Anthropic web search auth rejected (status=%s)", status)
        raise WebSearchProviderError(_AUTH_REJECTED_TEXT)
    if status == 429:
        _log.warning("Anthropic web search rate limited")
        raise WebSearchProviderError(_RATE_LIMIT_TEXT)
    if search_refused(body.get("model"), api_response, SEARCH_REFUSAL_WORDS["anthropic"]):
        _log.warning("Anthropic web search refused for model %r; learned, delegating",
                     body.get("model"))
        return None
    if 400 <= status < 500:
        _log.warning("Anthropic web search 4xx (status=%s)", status)
        raise WebSearchProviderError(_CLIENT_REJECTED_TEXT)
    if status >= 500:
        _log.warning("Anthropic web search 5xx (status=%s)", status)
        raise WebSearchProviderError(
            _shell.unavailable_text(_UPSTREAM_DOWN_TEXT, status, attempts)
        )
    return api_response


def _decode_blocks(api_response: Any) -> tuple[dict, list]:
    """``(decoded_root, content_blocks)`` from a 2xx body, or the undecodable error."""
    try:
        decoded = api_response.json()
    except ValueError as decode_exc:
        _log.warning("Anthropic web search body not JSON: %s", decode_exc)
        raise WebSearchProviderError(_UNDECODABLE_TEXT) from decode_exc

    if not isinstance(decoded, dict):
        _log.warning(
            "Anthropic web search root is not an object (kind=%r)",
            type(decoded).__name__,
        )
        raise WebSearchProviderError(_UNDECODABLE_TEXT)

    blocks = decoded.get("content")
    if not isinstance(blocks, list):
        _log.warning("Anthropic web search response missing content[] array")
        raise WebSearchProviderError(_UNDECODABLE_TEXT)
    return decoded, blocks


def anthropic_native_search(
    query: str,
    ctx: ToolContext,
    *,
    domains: dict[str, list[str]] | None = None,
) -> WebSearchResult:
    """Dispatch a web_search-enabled Messages request to the Anthropic API.

    Parameters
    ----------
    query:
        Free-form research prompt produced by the model. Trimmed before
        the network round-trip; a whitespace-only value raises
        ``WebSearchProviderError`` without any HTTP activity.
    ctx:
        Active ``ToolContext``. ``ctx.model`` (preferred) or
        ``ctx.agent_id`` (fallback) names the Claude model that will
        run the search; the handler refuses to dispatch when the
        resolved profile does not offer native search (see
        ``_model_is_capable``).
    domains:
        Optional ``{"allowed_domains": [...]}`` or
        ``{"blocked_domains": [...]}`` -- passed to the server tool verbatim.

    Returns
    -------
    WebSearchResult
        Provider tag ``"anthropic"``; ``model_id`` reflects the
        response's ``model`` field if present, otherwise the
        resolved request-side model identifier; ``answer`` glues
        every emitted ``text`` block; ``sources`` carries one entry
        per de-duplicated citation row.

    Raises
    ------
    WebSearchProviderError
        On every operational failure: missing credential, unsupported
        model, blank query, HTTP non-2xx response, network deadline
        exceeded, undecodable body, or a tool-side error block in the
        otherwise-200 response. The exception message is
        operator-friendly and never includes raw upstream content or
        credential values.
    """
    cleaned_query = (query or "").strip()
    if not cleaned_query:
        raise WebSearchProviderError(_BLANK_QUERY_TEXT)

    credential = _resolve_api_key(ctx)
    if not credential:
        raise WebSearchProviderError(_NO_CREDENTIAL_TEXT)

    target_model = (getattr(ctx, "model", None) or getattr(ctx, "agent_id", "") or "").strip()
    if not _model_is_capable(target_model):
        raise WebSearchProviderError(
            f"Anthropic web search is not supported for model {target_model!r}"
        )

    request_body: dict[str, Any] = {
        "model": target_model,
        "max_tokens": _MAX_OUTPUT_TOKENS,
        "messages": [
            {"role": "user", "content": cleaned_query},
        ],
        "tools": [_build_search_tool_spec(domains)],
    }
    request_headers = {
        "x-api-key": credential,
        "anthropic-version": _API_VERSION,
        "content-type": "application/json",
    }

    api_response = _post_search(ctx, request_headers, request_body)
    if api_response is None:
        return search_through_delegate(cleaned_query, ctx, target_model, _SEARCH_LABEL)
    decoded, blocks = _decode_blocks(api_response)

    tool_error = _flag_tool_result_error(blocks)
    if tool_error is not None:
        _log.warning("Anthropic web_search tool error_code=%s", tool_error)
        raise WebSearchProviderError(_TOOL_REPORTED_FAILURE_TEXT)

    answer_text = _join_answer(_harvest_text_fragments(blocks))
    sources = _project_sources(_harvest_citation_rows(blocks))
    if not sources:
        # No annotated citations on text blocks -- fall back to the raw
        # search-result rows from web_search_tool_result blocks so a
        # successful search round is never thrown away just because the
        # turn ended before the model synthesized a citation-bearing
        # response.
        sources = _project_sources_from_raw_results(
            _harvest_raw_search_results(blocks),
        )

    response_model = decoded.get("model")
    final_model_id = (
        str(response_model) if isinstance(response_model, str) and response_model
        else target_model
    )

    return WebSearchResult(
        query=cleaned_query,
        answer=answer_text,
        sources=sources,
        provider="anthropic",
        model_id=final_model_id,
    )


# The dispatch shell passes the call's domain lists only to handlers that say
# they take them (Gemini grounding has no such filter; the shell notes that).
anthropic_native_search.accepts_domain_filters = True  # type: ignore[attr-defined]
