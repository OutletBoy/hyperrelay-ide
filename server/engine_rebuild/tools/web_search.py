"""web_search.py -- Provider-aware dispatch shell for native web search.

The Rebuild engine treats web search as a provider-native capability:
each LLM provider (Anthropic, Google, OpenAI, xAI, DeepSeek, ...) ships
its own grounded-search surface, and the agent loop must route every
query through whichever provider the active session's agent is bound
to. This module is the dispatch shell. It owns these concerns:

* Decide the route from the active session's MODEL through the RESOLVED
  capability profile (`capabilities.resolve` -- the same `native_search`
  axis that decides whether the tool is offered, ADR-026), never a list of
  model names (CLAUDE.md sec-4.6). `agent_id` is never consulted.
* NO SILENT GAP (websearch, 2026-11-14): native search where the profile
  says so (Anthropic / Gemini through `_PROVIDER_HANDLERS`, OpenAI / xAI
  through their Responses one-shot), else the delegate the user set up,
  else one line naming the setting that turns search on.
* Validate the query (blank refused, over `MAX_QUERY_CHARS` refused with a
  named error, invalid UTF-8 made sendable) and the optional per-call
  `allowed_domains` / `blocked_domains` lists, passed to handlers that take
  them and noted on the result where not.
* The shared one-retry helper (`send_with_one_retry`) and the named
  timeout / 5xx error words the handlers raise (websearch S5).
* Serialize the `WebSearchResult` envelope onto the ToolResult contract.

Whether a search is ASKED first is not decided here: the tool's tier is
`mode_policy.Tier.NET_SEARCH` and the permission layer reads its posture.
Handlers themselves perform any provider HTTP work; this shell never
touches the network directly.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from typing import Any

import httpx

from server.engine_rebuild.capabilities import resolve
from server.engine_rebuild.model_router import Provider, detect_provider
from server.engine_rebuild.timeout_config import resolve_timeout
from server.engine_rebuild.tool_base import (
    BaseTool,
    ToolContext,
    ToolResult,
    ValidationResult,
)
from server.engine_rebuild.tools.web_search_result import WebSearchResult

__all__ = ["WebSearchTool", "WebSearchProviderError"]


# ---------------------------------------------------------------------------
# Typed exception raised by handlers
# ---------------------------------------------------------------------------


class WebSearchProviderError(Exception):
    """Raised by a handler when the upstream provider returns an
    operational failure (network error, quota exhaustion, malformed
    upstream payload, etc.).

    Distinct from the unimplemented-provider branch -- raising this
    exception means a handler IS registered for the resolved provider
    but its call could not produce a valid `WebSearchResult`. The
    dispatch shell forwards the exception's message verbatim into the
    user-visible ToolResult, so handler authors should ensure messages
    are operator-friendly and never leak credentials or internal state.
    """


# ---------------------------------------------------------------------------
# Provider handler registry
# ---------------------------------------------------------------------------


_HandlerType = Callable[[str, ToolContext], WebSearchResult]

# Module-level registry. Empty in Wave 3e Task 2; subsequent tasks add
# entries by direct assignment, e.g.:
#     from server.engine_rebuild.tools import web_search
#     web_search._PROVIDER_HANDLERS["gemini"] = _gemini_handler
# The dispatch shell consults this dict on every execute() call so a
# late-installed handler is observable immediately without any tool
# instance recreation.
_PROVIDER_HANDLERS: dict[str, _HandlerType] = {}


# ---------------------------------------------------------------------------
# Provider derivation -- MODEL-based (single source with the descriptor)
# ---------------------------------------------------------------------------

# Map the `model_router.Provider` enum onto this tool's handler-registry
# namespace. The registry is keyed by the family each provider markets its
# search under ("gemini", "anthropic", ...), which intentionally diverges
# from the enum's corporate naming: Google-family models resolve to
# Provider.GOOGLE and Vertex-pathed Google models to Provider.VERTEX, but
# both serve Gemini grounding, so both map to "gemini". A provider with no
# entry (or a None/unclassifiable model) falls through to "unknown", which
# routes execute() into the clean-negative-state branch.
_PROVIDER_TO_REGISTRY: dict[Provider, str] = {
    Provider.ANTHROPIC: "anthropic",
    Provider.GOOGLE: "gemini",
    Provider.VERTEX: "gemini",
    Provider.OPENAI: "openai",
    Provider.XAI: "xai",
    Provider.DEEPSEEK: "deepseek",
}

_UNKNOWN_PROVIDER = "unknown"

# Vertex-routed Google models carry this prefix; `detect_provider` classifies
# the raw id as VERTEX (correct for ROUTING). Stripping it here lets the
# resolution see the underlying Gemini id and resolve through Provider.GOOGLE
# -- mirroring `agent_capabilities._bare_model_id` (and the `vertex_stream`
# strip precedent) so the dispatch's provider family is identical to the
# descriptor's (ADR-026). The VERTEX entry above is the belt-and-suspenders
# fallback for any vertex id this Google-only strip does not touch.
_VERTEX_GOOGLE_PREFIX = "publishers/google/models/"


def _bare_model_id(model_id: str) -> str:
    """Strip the Vertex `publishers/google/models/` prefix; passthrough otherwise."""
    return (
        model_id[len(_VERTEX_GOOGLE_PREFIX):]
        if model_id.startswith(_VERTEX_GOOGLE_PREFIX)
        else model_id
    )

# Vertex serves Claude under this prefix. The id resolves to its own Claude row
# (capabilities.resolver), but no Anthropic-search route exists on Vertex here,
# so the resolved profile reports no native search and the call takes the
# delegate or the line (websearch S2).
_VERTEX_ANTHROPIC_PREFIX = "publishers/anthropic/models/"

# The resolved capability family -> the handler-registry key. Families with no
# entry here have no native search surface and take the delegate or the line.
_FAMILY_TO_REGISTRY: dict[str, str] = {
    Provider.ANTHROPIC.value: "anthropic",
    Provider.GOOGLE.value: "gemini",
    Provider.OPENAI.value: "openai",
    Provider.XAI.value: "xai",
    Provider.DEEPSEEK.value: "deepseek",
}

# Families whose native search is the Responses one-shot (no registry entry:
# their search normally rides the main stream; when the dispatched tool is
# reached instead, the seat's own model and key run the one-shot).
_RESPONSES_FAMILIES = frozenset({"openai", "xai"})

# The query cap (websearch S5 / limits-fail-closed). A longer query is refused
# with a named error -- never cut silently, which would change its meaning.
MAX_QUERY_CHARS = 2000

# Per-call domain lists (Claude Code's WebSearch takes them). Passed to the
# handlers that support them; elsewhere the search runs and the result says so.
DOMAIN_FIELDS: tuple[str, str] = ("allowed_domains", "blocked_domains")
MAX_DOMAINS = 100

# S5: one try plus ONE retry, after a short pause, on a timeout or a 5xx.
_MAX_ATTEMPTS = 2
_RETRY_BACKOFF_SECONDS = 0.5

# S3: the one line a seat with no search source answers -- naming the setting.
_SETTING_PATH = "Settings > Model providers > Web search delegate"

# Said on a result when the call gave a domain list the search could not apply.
_DOMAIN_NOTE = (
    "This search could not be limited to the domains asked for (this provider's "
    "search takes no domain list), so results may come from any site."
)


def _retry_pause() -> None:
    """The short wait before the one retry (a test seam)."""
    time.sleep(_RETRY_BACKOFF_SECONDS)


def send_with_one_retry(send: Callable[[], Any]) -> tuple[Any, int]:
    """Run *send* (one HTTP request returning a response) and retry it ONCE,
    after a short pause, when it times out or answers 5xx.

    Returns ``(response, attempts)``. A timeout on the last attempt re-raises
    the ``httpx.TimeoutException`` for the handler to name; any other error
    (including the person's Stop, a ``WebSearchProviderError``) is never
    retried. Shared by the Anthropic and Gemini handlers.
    """
    attempt = 0
    while True:
        attempt += 1
        try:
            response = send()
        except httpx.TimeoutException:
            if attempt >= _MAX_ATTEMPTS:
                raise
            _retry_pause()
            continue
        if getattr(response, "status_code", 0) >= 500 and attempt < _MAX_ATTEMPTS:
            _retry_pause()
            continue
        return response, attempt


def _tries_text(attempts: int) -> str:
    return "tried twice" if attempts == 2 else f"tried {attempts} times"


def timed_out_text(label: str) -> str:
    """The named timeout error: the provider and the seconds waited per try."""
    seconds = resolve_timeout("web_search_read")
    return (
        f"{label} timed out after {seconds:g} s ({_tries_text(_MAX_ATTEMPTS)}). "
        f"Try again, or ask a narrower question."
    )


def unavailable_text(base: str, status: int, attempts: int) -> str:
    """The named 5xx error: the provider's own words, the status, the tries."""
    return f"{base} (HTTP {status}, {_tries_text(attempts)})"


def _no_source_line(model: Any) -> str:
    label = model.strip() if isinstance(model, str) and model.strip() else ""
    who = f"model {label[:80]!r}" if label else "this seat (no model is set)"
    return (
        f"Web search is off for {who}: it has no search of its own and no web "
        f"search delegate is set. Turn one on in {_SETTING_PATH} (pick a model "
        f"that can search), then search again."
    )


def _sendable(text: str) -> str:
    """A query with invalid UTF-8 (lone surrogates) made sendable: each bad
    code point becomes '?', the rest is sent unchanged."""
    return text.encode("utf-8", "replace").decode("utf-8")


def _domain_filters(params: dict) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for field in DOMAIN_FIELDS:
        values = params.get(field)
        if values:
            out[field] = [v.strip() for v in values]
    return out


# Canonical sanitized message for unexpected handler failures. Anti-
# pattern #4 hygiene -- the operator sees a clean negative-state line,
# never the exception class or its str repr.
_UNEXPECTED_FAILURE_MESSAGE = (
    "Web search failed due to an internal provider error. "
    "Retry the query or contact the operator if the failure persists."
)


# ---------------------------------------------------------------------------
# Tool implementation
# ---------------------------------------------------------------------------


class WebSearchTool(BaseTool):
    """Dispatch web search through the active session's provider."""

    # The grounded answer IS the deliverable -- it must reach the model
    # inline regardless of its length. Never offload to placeholder.
    allow_offload = False

    @property
    def name(self) -> str:
        return "web_search"

    def description(self) -> str:
        # BCG-composed from behavioral intent statement: "Tell the model
        # that this tool runs a web search through whichever provider
        # the current agent uses; the model supplies the query string."
        # Recompose freshly from the intent statement if a rewrite is
        # needed -- never carry forward wording from prior versions.
        return (
            "Issue a web search through the provider bound to the active "
            "agent. Supply a single `query` string describing what you "
            "want to learn about; the provider chooses how many sources "
            "to return and includes a short answer when it is confident "
            "in one. Use this tool when the conversation needs current "
            "or external information that is not already in context."
        )

    def input_schema(self) -> dict:
        return {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "Free-form question or keyword phrase "
                    "to research via the active provider's web search.",
                },
                "allowed_domains": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Optional: only return results from these "
                    "domains. Do not combine with blocked_domains.",
                },
                "blocked_domains": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Optional: never return results from these "
                    "domains. Do not combine with allowed_domains.",
                },
            },
            "required": ["query"],
        }

    def non_path_class(self) -> str:
        return (
            "query is a search string"
        )

    def validate(self, params: dict, ctx: ToolContext) -> ValidationResult:  # noqa: ARG002
        query = params.get("query", "")
        if not isinstance(query, str) or not query.strip():
            return ValidationResult.fail(
                "parameter 'query' must be a non-empty string"
            )
        if len(query.strip()) > MAX_QUERY_CHARS:
            return ValidationResult.fail(
                f"parameter 'query' is {len(query.strip())} characters; web search "
                f"takes at most {MAX_QUERY_CHARS} -- ask a shorter question"
            )
        given = []
        for field in DOMAIN_FIELDS:
            values = params.get(field)
            if values is None:
                continue
            if (not isinstance(values, list) or len(values) > MAX_DOMAINS
                    or not all(isinstance(v, str) and v.strip() for v in values)):
                return ValidationResult.fail(
                    f"parameter {field!r} must be a list of up to {MAX_DOMAINS} "
                    f"domain names"
                )
            if values:
                given.append(field)
        if len(given) > 1:
            return ValidationResult.fail(
                "give allowed_domains or blocked_domains, not both"
            )
        return ValidationResult.ok()

    def is_read_only(self, params: dict) -> bool:  # noqa: ARG002
        return True

    def is_concurrency_safe(self, params: dict) -> bool:  # noqa: ARG002
        # Each handler is responsible for its own concurrency story; the
        # dispatch shell holds no shared mutable state across calls.
        return True

    # -- Provider derivation ------------------------------------------------

    def _provider_for_ctx(self, ctx: ToolContext) -> str:
        """Resolve the handler-registry key from the active session's MODEL.

        Resolution shares its single source with the capability descriptor
        (`agent_capabilities._normalize_provider`): `model_router.detect_provider`
        decides the provider family, so the provider that DISPATCHES a query is
        always the one whose descriptor LIT the web-search toggle (ADR-026). A
        Vertex-pathed Gemini id is stripped to its bare id first -- mirroring the
        descriptor's `_bare_model_id` -- so it resolves through the Google family
        rather than the generic Vertex route. A None/blank model, or one whose
        family has no handler-registry entry, yields `"unknown"`, routing
        execute() into the clean-negative-state branch.

        `agent_id` is intentionally NOT consulted: a free-form agent name does
        not encode its model-provider, and prefix-matching it (the prior
        implementation) disagreed with the descriptor whenever the two drifted --
        the dispatch bug this resolution fixes.
        """
        model_id = ctx.model.strip() if isinstance(ctx.model, str) else ""
        if not model_id:
            return _UNKNOWN_PROVIDER
        if model_id.lower().startswith(_VERTEX_ANTHROPIC_PREFIX):
            return "anthropic"   # a Claude model served on Vertex (websearch S2)
        provider = detect_provider(_bare_model_id(model_id))
        return _PROVIDER_TO_REGISTRY.get(provider, _UNKNOWN_PROVIDER)

    def _route(self, ctx: ToolContext) -> tuple[str, bool]:
        """``(registry_key, native_ok)`` for this call, from the RESOLVED
        capability profile -- the same ``native_search`` axis that decides
        whether the tool is offered (ADR-026), read once per call.

        A missing, malformed or unresolvable model id is ``("unknown", False)``:
        the call takes the delegate or the line, never a crash (sec-4.6).
        """
        model_id = ctx.model.strip() if isinstance(ctx.model, str) else ""
        if not model_id:
            return _UNKNOWN_PROVIDER, False
        try:
            profile = resolve(model_id, {"provider": "", "model": model_id})
        except Exception:
            return _UNKNOWN_PROVIDER, False
        key = _FAMILY_TO_REGISTRY.get(profile.capability_family, _UNKNOWN_PROVIDER)
        return key, bool(profile.native_search)

    def _run_native(
        self, key: str, query: str, domains: dict, ctx: ToolContext
    ) -> tuple[WebSearchResult | None, str | None]:
        """Run the seat's OWN search. ``(None, None)`` when this family has no
        dispatched surface (the caller then takes the delegate or the line)."""
        handler = _PROVIDER_HANDLERS.get(key)
        if handler is not None:
            if domains and getattr(handler, "accepts_domain_filters", False):
                return handler(query, ctx, domains=domains), None
            return handler(query, ctx), (_DOMAIN_NOTE if domains else None)
        if key in _RESPONSES_FAMILIES:
            if not (ctx.api_key or "").strip():
                raise WebSearchProviderError(
                    f"{key} web search needs this seat's API key, and none is set. "
                    f"Add the key to the seat, or set {_SETTING_PATH}."
                )
            # LAZY: delegate_search imports this module (see execute()).
            from server.engine_rebuild.tools import delegate_search as _ds
            return _ds.responses_delegate_search(query, ctx), (
                _DOMAIN_NOTE if domains else None)
        return None, None

    def _result(self, envelope: WebSearchResult, note: str | None) -> ToolResult:
        content = envelope.to_model_json()
        if note:
            body = json.loads(content)
            body["note"] = note
            content = json.dumps(body)
        return self._enforce_result_limit(ToolResult(content=content, is_error=False))

    # -- Dispatch -----------------------------------------------------------

    def execute(self, params: dict, ctx: ToolContext) -> ToolResult:
        """Search natively where the resolved profile says so, else through the
        delegate the user set up, else answer the one line naming the setting
        (websearch S3). Never an empty result presented as "nothing found"."""
        query = _sendable(params["query"].strip())
        domains = _domain_filters(params)
        key, native_ok = self._route(ctx)

        if native_ok:
            try:
                envelope, note = self._run_native(key, query, domains, ctx)
            except WebSearchProviderError as exc:
                return ToolResult(content=str(exc), is_error=True)
            except Exception:
                # Anti-pattern #4 hygiene: never leak handler internals into
                # the model-visible ToolResult.
                return ToolResult(content=_UNEXPECTED_FAILURE_MESSAGE, is_error=True)
            if envelope is not None:
                # The COMPACT, model-visible projection (`to_model_json`), not the
                # full `to_json`: it stays inline under the dispatcher's size
                # budget and remains a valid envelope for the frontend card.
                return self._result(envelope, note)

        if ctx.web_search_delegate_model:
            # Delegated web search: route the query to the delegate via a
            # delegate-bound ToolContext (ctx'). LAZY import: delegate_search
            # imports THIS module's dispatch internals at load, so a module-top
            # import would form a web_search <-> delegate_search cycle.
            from server.engine_rebuild.tools.delegate_search import delegate_search
            import dataclasses
            # argonglobal: the project and route travel WITH the key --
            # the delegate's own, never the active agent's.
            ctx_prime = dataclasses.replace(
                ctx,
                model=ctx.web_search_delegate_model,
                api_key=ctx.web_search_delegate_api_key,
                vertex_project=ctx.web_search_delegate_vertex_project,
                vertex_route=ctx.web_search_delegate_vertex_route,
            )
            try:
                envelope = delegate_search(query, ctx_prime)
            except WebSearchProviderError as exc:
                return ToolResult(content=str(exc), is_error=True)
            except Exception:
                return ToolResult(content=_UNEXPECTED_FAILURE_MESSAGE, is_error=True)
            return self._result(envelope, _DOMAIN_NOTE if domains else None)

        return ToolResult(content=_no_source_line(ctx.model), is_error=True)


# ---------------------------------------------------------------------------
# Provider handler installations
# ---------------------------------------------------------------------------
#
# Concrete provider integrations register themselves below. The import
# is deferred to the bottom of the module so that the registration
# happens AFTER `_PROVIDER_HANDLERS` and `WebSearchProviderError` are
# defined, and so that the side-effect lands at module-load time
# without circular-import risk against the providers package.
from server.engine_rebuild.providers import gemini_grounding as _gemini_grounding  # noqa: E402

_PROVIDER_HANDLERS["gemini"] = _gemini_grounding.gemini_grounding_handler

from server.engine_rebuild.providers import anthropic_native_search as _anthropic_native_search  # noqa: E402

_PROVIDER_HANDLERS["anthropic"] = _anthropic_native_search.anthropic_native_search
