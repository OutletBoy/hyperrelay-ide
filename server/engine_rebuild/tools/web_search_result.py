"""
web_search_result.py -- Provider-agnostic envelope for web search results.

Every native-provider web search integration (Anthropic, Google, OpenAI,
xAI, DeepSeek, etc.) projects its raw response onto these dataclasses
before the result crosses the agent-loop boundary. The frontend
deserializes one stable contract; the providers' shape differences are
absorbed at the normalization layer that produces these objects.

Two concrete frozen dataclasses live here:

* `WebSearchSource` -- a single citable source row (URL, title, snippet,
  optional favicon and publish-time fields).
* `WebSearchResult` -- the envelope wrapping the query, an optional
  synthesized answer, the ordered list of sources, and a small audit
  trail (provider name + model id) so downstream consumers know which
  upstream produced the payload.

Both types are immutable. Round-trip serialization is delivered by
`to_json()` and the `from_json()` class method. Malformed input or
missing required keys raise `WebSearchResultParseError`, which carries
the offending payload truncated to <=200 chars to make incident triage
cheap without leaking unbounded provider output into log streams.

Pure stdlib. No third-party dependencies.
"""

from __future__ import annotations

import dataclasses
import json
from typing import Any

__all__ = [
    "WebSearchSource",
    "WebSearchResult",
    "WebSearchResultParseError",
]


# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

# Cap on how much of an offending payload is reproduced inside a parse
# error message. Triage benefits from seeing the head of the input;
# embedding multi-kilobyte provider blobs in exception text does not.
_ERROR_PAYLOAD_LIMIT = 200

_REQUIRED_ENVELOPE_FIELDS: frozenset[str] = frozenset(
    {"query", "sources", "provider"}
)
_REQUIRED_SOURCE_FIELDS: frozenset[str] = frozenset({"url", "title", "snippet"})

# Model-visible projection tuning (see `to_model_json`). These bound the
# compact surface that the agent loop feeds back to the model so a normal
# search result stays UNDER the dispatcher's inline size budget and is never
# externalized to a placeholder. The caps are deliberate, not incidental:
# * _MODEL_SOURCE_CAP -- how many sources survive onto the model surface.
#   Provider relevance order is preserved, so the head of the list is the
#   most relevant; rows beyond the cap are dropped from the MODEL surface
#   only (the full set stays on `to_json`).
# * _MODEL_SNIPPET_LIMIT -- per-source snippet character ceiling (truncation
#   marker included), so a handful of verbose snippets cannot reinflate the
#   surface past the budget.
_MODEL_SOURCE_CAP = 10
_MODEL_SNIPPET_LIMIT = 200
_SNIPPET_TRUNCATION_MARKER = "..."


# ---------------------------------------------------------------------------
# Typed exception
# ---------------------------------------------------------------------------


class WebSearchResultParseError(ValueError):
    """Raised when `WebSearchResult.from_json` cannot reconstruct an
    envelope from its input.

    Inherits from `ValueError` so callers that catch the broader category
    still see the failure, while code that explicitly cares about parse
    failures can narrow on this subclass.

    The string form embeds the offending payload truncated to
    `_ERROR_PAYLOAD_LIMIT` characters; the truncated suffix is replaced
    with an ellipsis marker so the truncation is visually obvious.
    """


# ---------------------------------------------------------------------------
# Dataclasses
# ---------------------------------------------------------------------------


@dataclasses.dataclass(frozen=True)
class WebSearchSource:
    """A single citable source returned from a web search.

    Required fields capture what every provider always supplies. Optional
    fields hold provider-specific enrichment that may be absent without
    invalidating the source.
    """

    url: str
    title: str
    snippet: str
    favicon_url: str | None = None
    published_iso: str | None = None


@dataclasses.dataclass(frozen=True)
class WebSearchResult:
    """Normalized envelope for a single web-search invocation.

    `sources` preserves the order the provider returned (the provider's
    relevance ranking is not re-sorted here). `provider` and `model_id`
    form an audit trail so downstream consumers know which upstream
    produced the payload; `model_id` is optional because not every
    provider exposes a stable identifier per request.
    """

    query: str
    answer: str | None
    sources: list[WebSearchSource]
    provider: str
    model_id: str | None

    # ----- Serialization --------------------------------------------------

    def to_json(self) -> str:
        """Return the envelope as a UTF-8 JSON string.

        Field ordering matches the declaration order documented in the
        module docstring. `ensure_ascii=False` is set so unicode glyphs
        survive as literal characters rather than `\\uXXXX` escapes.
        """
        envelope: dict[str, Any] = {
            "query": self.query,
            "answer": self.answer,
            "sources": [
                {
                    "url": src.url,
                    "title": src.title,
                    "snippet": src.snippet,
                    "favicon_url": src.favicon_url,
                    "published_iso": src.published_iso,
                }
                for src in self.sources
            ],
            "provider": self.provider,
            "model_id": self.model_id,
        }
        return json.dumps(envelope, ensure_ascii=False)

    def to_model_json(self) -> str:
        """Return the COMPACT, model-visible projection of the envelope.

        Distinct from `to_json`, which is the full, lossless serialization
        used for storage, round-trip, and the frontend rich card. This
        projection is the surface the agent loop feeds back to the model on
        the next turn. The full per-source enrichment (`favicon_url`,
        `published_iso`) across 15-20 sources inflates the body past the
        dispatcher's inline size budget; the whole result then gets
        externalized to a placeholder and the model proceeds WITHOUT the
        search it just ran. This projection keeps the body inline by:

        * dropping `favicon_url` and `published_iso` (decorative on the model
          surface; the model cites by url + title),
        * capping the source list to the top `_MODEL_SOURCE_CAP` rows
          (provider relevance order is preserved, so the head is the most
          relevant), and
        * truncating each snippet to `_MODEL_SNIPPET_LIMIT` chars.

        The output stays a VALID `WebSearchResult` envelope -- same
        `query`/`answer`/`sources`/`provider`/`model_id` shape, each source
        still carrying the required `url`/`title`/`snippet` fields -- so the
        frontend card's recognition gate continues to accept it and
        `from_json` can reparse it. Absent favicon/published fields degrade
        gracefully in the card (globe-glyph fallback, no published line).
        """
        envelope: dict[str, Any] = {
            "query": self.query,
            "answer": self.answer,
            "sources": [
                {
                    "url": src.url,
                    "title": src.title,
                    "snippet": _truncate_snippet(src.snippet, _MODEL_SNIPPET_LIMIT),
                }
                for src in self.sources[:_MODEL_SOURCE_CAP]
            ],
            "provider": self.provider,
            "model_id": self.model_id,
        }
        return json.dumps(envelope, ensure_ascii=False)

    # ----- Deserialization ------------------------------------------------

    @classmethod
    def from_json(cls, raw: str) -> "WebSearchResult":
        """Reconstruct an envelope from its JSON serialization.

        Raises `WebSearchResultParseError` for any of:
        * malformed JSON,
        * a non-object root,
        * missing required envelope or source fields,
        * a `sources` value that is not a list,
        * a source entry that is not an object.

        The error message embeds the offending payload truncated to
        `_ERROR_PAYLOAD_LIMIT` characters.
        """
        try:
            decoded = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise WebSearchResultParseError(
                _format_error("malformed JSON", raw, detail=str(exc))
            ) from exc

        if not isinstance(decoded, dict):
            raise WebSearchResultParseError(
                _format_error("root JSON value must be an object", raw)
            )

        missing = _REQUIRED_ENVELOPE_FIELDS - set(decoded.keys())
        if missing:
            raise WebSearchResultParseError(
                _format_error(
                    f"missing required envelope field(s): {sorted(missing)}",
                    raw,
                )
            )

        sources_raw = decoded["sources"]
        if not isinstance(sources_raw, list):
            raise WebSearchResultParseError(
                _format_error("envelope field 'sources' must be a list", raw)
            )

        sources: list[WebSearchSource] = []
        for index, item in enumerate(sources_raw):
            if not isinstance(item, dict):
                raise WebSearchResultParseError(
                    _format_error(
                        f"source at index {index} must be an object", raw
                    )
                )
            source_missing = _REQUIRED_SOURCE_FIELDS - set(item.keys())
            if source_missing:
                raise WebSearchResultParseError(
                    _format_error(
                        f"source at index {index} missing required field(s): "
                        f"{sorted(source_missing)}",
                        raw,
                    )
                )
            sources.append(
                WebSearchSource(
                    url=item["url"],
                    title=item["title"],
                    snippet=item["snippet"],
                    favicon_url=item.get("favicon_url"),
                    published_iso=item.get("published_iso"),
                )
            )

        return cls(
            query=decoded["query"],
            answer=decoded.get("answer"),
            sources=sources,
            provider=decoded["provider"],
            model_id=decoded.get("model_id"),
        )


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------


def _truncate_snippet(snippet: str, limit: int) -> str:
    """Truncate `snippet` so its length never exceeds `limit` characters.

    Snippets already within the limit pass through unchanged. Over-long
    snippets are sliced to leave room for the trailing truncation marker,
    trailing whitespace at the cut is stripped, and the marker is appended;
    the returned string's total length is therefore <= `limit`. The marker
    is plain ASCII so it survives any downstream cp1252 transport.
    """
    if len(snippet) <= limit:
        return snippet
    keep = max(0, limit - len(_SNIPPET_TRUNCATION_MARKER))
    return snippet[:keep].rstrip() + _SNIPPET_TRUNCATION_MARKER


def _format_error(reason: str, raw: str, detail: str | None = None) -> str:
    """Compose a parse-error message that includes a truncated payload.

    The payload is sliced to `_ERROR_PAYLOAD_LIMIT` characters; an
    ellipsis marker indicates truncation occurred. `detail`, when given,
    is appended in parentheses so the underlying decoder message survives
    without escaping the truncation budget.
    """
    if len(raw) > _ERROR_PAYLOAD_LIMIT:
        snippet = raw[:_ERROR_PAYLOAD_LIMIT] + "...[truncated]"
    else:
        snippet = raw
    base = f"WebSearchResult parse failure: {reason}"
    if detail:
        base = f"{base} ({detail})"
    return f"{base}; payload={snippet!r}"
