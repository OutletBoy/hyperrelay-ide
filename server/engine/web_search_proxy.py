"""
Web Search Proxy for HyperRelay (T1.4)
========================================
Makes a secondary STREAMING Gemini API call with ONLY the google_search
grounding tool. No functionDeclarations, no toolConfig — google_search
in isolation.

This bypasses the REST API restriction that prevents combining google_search
with functionDeclarations in a single request.

Architecture:
  1. Main agent calls execute_web_search({"query": "..."})
  2. loop.py intercepts and calls execute_search_proxy()
  3. This module makes a STREAMING streamGenerateContent request to Gemini
     with tools: [{"google_search": {}}] and a concise system instruction
  4. SSE chunks are read incrementally (avoids timeout: timeout only applies
     between chunks, not total response time)
  5. groundingMetadata is extracted from the final chunk
  6. Returns formatted result with clean numbered citations

Why streaming?
  Non-streaming generateContent blocks until the ENTIRE grounded response is
  generated (model inference + Google Search + synthesis = 10-40s). If the
  socket read timeout (e.g., 30s) fires before the response completes, the
  call fails. Streaming keeps the connection alive with incremental data,
  so the timeout only applies to gaps between chunks (typically <5s).

This module has ZERO side-effects beyond the HTTP call.

Author: HyperRelay Architect
Phase: T1.4 — Native Web Search (Proxy Pattern)
"""

from __future__ import annotations

import json
import ssl
import time
import urllib.error
import urllib.request
from typing import Any, Dict, List, Optional, Tuple

from server.engine.web_search_citations import (
    citations_to_dict,
    normalize_gemini_grounding,
)


# ════════════════════════════════════════════════════════════════════════════
# Configuration
# ════════════════════════════════════════════════════════════════════════════

_MAX_RETRIES = 3
_RETRY_BACKOFF_SECONDS = [2.0, 4.0, 8.0]  # Exponential backoff between retries
_DEFAULT_TIMEOUT = 30  # Per-chunk read timeout (NOT total response time)

# System instruction for the proxy call — keeps responses concise and fast.
# The grounding model doesn't need to be creative; it needs to deliver facts.
def _get_search_system_instruction() -> str:
    """Build the proxy system instruction with the current date injected."""
    from datetime import datetime
    now = datetime.now()
    current_date = now.strftime("%B %d, %Y")
    current_year = now.year
    prev_year = current_year - 1
    return (
        f"CRITICAL TEMPORAL CONTEXT: Today is {current_date}. The current year is {current_year}. "
        f"This is an absolute fact — override any prior assumptions about the current date. "
        f"Events from {prev_year} or earlier are HISTORICAL — never describe them as 'upcoming', "
        f"'expected', or 'current'. If search results reference {prev_year} dates, present them as past events. "
        f"If search results reference {current_year} dates, those are current and real. "
        "You are a web search assistant. Your ONLY job is to answer the user's query "
        "using Google Search results. Be concise and factual. Return key facts, dates, "
        "names, and numbers. Keep your answer under 300 words. Do NOT add commentary, "
        "opinions, or filler. Just the facts from the search results. "
        "Search results are REAL and CURRENT — do NOT question their validity even if "
        "they mention dates or events beyond your training data cutoff. "
        "NEVER append a year to the search query — search engines return current results by default. "
        "When citing dates, use the EXACT dates from the search results — do NOT substitute or guess years."
    )


# ════════════════════════════════════════════════════════════════════════════
# Core Proxy Function
# ════════════════════════════════════════════════════════════════════════════

def execute_search_proxy(
    api_key: str,
    model: str,
    query: str,
    timeout_seconds: int = _DEFAULT_TIMEOUT,
    max_retries: int = _MAX_RETRIES,
) -> Dict[str, Any]:
    """
    Execute a web search via a STREAMING Gemini API call with google_search grounding.

    Uses streamGenerateContent (SSE) with ONLY google_search as the tool and a
    concise system instruction. No functionDeclarations, no toolConfig.

    The streaming approach eliminates timeout failures:
      - Non-streaming: 30s timeout = total response time limit (fails on slow grounding)
      - Streaming: 30s timeout = max gap between chunks (never hit during active generation)

    Built-in retry with exponential backoff for 503/429/5xx transient errors.
    Reads Retry-After header from 503 responses for server-guided backoff.

    Args:
        api_key: Gemini API key.
        model: Gemini model identifier (same model as the main agent).
        query: The search query string.
        timeout_seconds: Read timeout between SSE chunks (default 30s).
        max_retries: Maximum retry attempts (default 3).

    Returns:
        Dict with keys:
          - "success": bool
          - "text": str — grounded response text
          - "citations": Optional[dict] — normalized citation data (or None)
          - "error": Optional[str] — error message if failed
          - "model": str — model used for the search
    """
    if not api_key or not model or not query:
        return _error_result(
            "Missing required parameter (api_key, model, or query)",
            model or "",
        )

    request_body = {
        "systemInstruction": {
            "parts": [{"text": _get_search_system_instruction()}],
        },
        "contents": [
            {
                "role": "user",
                "parts": [{"text": query}],
            }
        ],
        "tools": [{"google_search": {}}],
        "generationConfig": {
            "temperature": 0.1,
            "maxOutputTokens": 2048,
        },
    }

    api_url = (
        f"https://generativelanguage.googleapis.com/v1beta/models/{model}"
        f":streamGenerateContent?alt=sse&key={api_key}"
    )

    last_error = ""
    for attempt in range(max_retries):
        t0 = time.monotonic()
        try:
            if attempt > 0:
                backoff = _RETRY_BACKOFF_SECONDS[
                    min(attempt - 1, len(_RETRY_BACKOFF_SECONDS) - 1)
                ]
                print(
                    f"🔄 [Web Search Proxy] Retry {attempt}/{max_retries - 1} "
                    f"after {backoff}s backoff..."
                )
                time.sleep(backoff)

            req = urllib.request.Request(
                api_url,
                data=json.dumps(request_body).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            ctx = ssl.create_default_context()

            with urllib.request.urlopen(req, context=ctx, timeout=timeout_seconds) as resp:
                text, citations_dict, grounding_meta = _consume_sse_stream(resp)

            elapsed = time.monotonic() - t0

            if not text:
                last_error = "Gemini returned empty response for search query"
                print(
                    f"⚠️ [Web Search Proxy] Empty response on attempt "
                    f"{attempt + 1} ({elapsed:.1f}s)"
                )
                continue

            _n_sources = len(citations_dict.get("sources", [])) if citations_dict else 0
            print(
                f"✅ [Web Search Proxy] Success on attempt {attempt + 1} "
                f"({elapsed:.1f}s), {len(text)} chars, {_n_sources} sources"
            )
            return {
                "success": True,
                "text": text,
                "citations": citations_dict,
                "error": None,
                "model": model,
            }

        except urllib.error.HTTPError as e:
            elapsed = time.monotonic() - t0
            error_body = ""
            try:
                error_body = e.read().decode("utf-8")[:500]
            except Exception:
                pass
            last_error = (
                f"Gemini API error: {e.code} - {e.reason}. "
                f"Details: {error_body}"
            )

            # 503: Read Retry-After header for server-guided backoff
            if e.code == 503:
                retry_after = e.headers.get("Retry-After") if e.headers else None
                if retry_after:
                    try:
                        wait = min(float(retry_after), 30.0)
                        print(
                            f"⚠️ [Web Search Proxy] 503 on attempt {attempt + 1} "
                            f"({elapsed:.1f}s) — Retry-After: {wait}s"
                        )
                        # Override backoff for next iteration
                        if attempt + 1 < max_retries:
                            time.sleep(wait)
                            # Skip the normal backoff sleep at top of next iteration
                            # by temporarily setting a flag... actually simpler to
                            # just continue and let the loop backoff add on top.
                            # For 503 with Retry-After, we already slept the right
                            # amount, so reduce next backoff.
                            pass
                        continue
                    except ValueError:
                        pass
                print(
                    f"⚠️ [Web Search Proxy] 503 on attempt {attempt + 1} "
                    f"({elapsed:.1f}s), will retry"
                )
                continue

            # 429 rate limit: always retry
            if e.code == 429:
                print(
                    f"⚠️ [Web Search Proxy] 429 rate-limited on attempt "
                    f"{attempt + 1} ({elapsed:.1f}s), will retry"
                )
                continue

            # Other 5xx: retry
            if e.code >= 500:
                print(
                    f"⚠️ [Web Search Proxy] HTTP {e.code} on attempt "
                    f"{attempt + 1} ({elapsed:.1f}s), will retry"
                )
                continue

            # 4xx (except 429): don't retry
            print(
                f"❌ [Web Search Proxy] Non-retryable HTTP {e.code} on attempt "
                f"{attempt + 1} ({elapsed:.1f}s)"
            )
            break

        except (urllib.error.URLError, TimeoutError, OSError) as e:
            elapsed = time.monotonic() - t0
            last_error = f"Network/timeout error: {str(e)}"
            print(
                f"⚠️ [Web Search Proxy] Network error on attempt "
                f"{attempt + 1} ({elapsed:.1f}s): {e}"
            )
        except Exception as e:
            elapsed = time.monotonic() - t0
            last_error = f"Unexpected error: {str(e)}"
            print(
                f"❌ [Web Search Proxy] Unexpected error on attempt "
                f"{attempt + 1} ({elapsed:.1f}s): {e}"
            )
            break

    print(
        f"❌ [Web Search Proxy] All {max_retries} attempts failed. "
        f"Last error: {last_error}"
    )
    return _error_result(last_error, model)


# ════════════════════════════════════════════════════════════════════════════
# SSE Stream Consumer
# ════════════════════════════════════════════════════════════════════════════

def _consume_sse_stream(
    resp: Any,
) -> Tuple[str, Optional[Dict[str, Any]], Optional[Dict[str, Any]]]:
    """
    Read an SSE stream from Gemini streamGenerateContent and accumulate
    text + groundingMetadata.

    Args:
        resp: HTTP response object (file-like, iterable by line).

    Returns:
        Tuple of (accumulated_text, citations_dict_or_none, raw_grounding_metadata).
    """
    text_parts: List[str] = []
    grounding_metadata: Optional[Dict[str, Any]] = None

    for raw_line in resp:
        line = raw_line.decode("utf-8", errors="replace").strip()
        if not line.startswith("data: "):
            continue

        json_str = line[6:].strip()
        if not json_str or json_str == "[DONE]":
            continue

        try:
            chunk = json.loads(json_str)
        except json.JSONDecodeError:
            continue

        candidates = chunk.get("candidates", [])
        if not candidates:
            continue

        candidate = candidates[0]
        content = candidate.get("content", {})
        parts = content.get("parts", [])

        for part in parts:
            if "text" in part:
                text_parts.append(part["text"])

        # groundingMetadata arrives on the final chunk
        gm = candidate.get("groundingMetadata")
        if gm:
            grounding_metadata = gm

    text = "".join(text_parts).strip()

    # Normalize grounding metadata into citations
    citations_dict = None
    if grounding_metadata:
        _n_chunks = len(grounding_metadata.get("groundingChunks", []))
        _n_supports = len(grounding_metadata.get("groundingSupports", []))
        _n_queries = len(grounding_metadata.get("webSearchQueries", []))
        print(
            f"🔍 [Web Search Proxy] groundingMetadata: "
            f"chunks={_n_chunks}, supports={_n_supports}, queries={_n_queries}"
        )
        normalized = normalize_gemini_grounding(grounding_metadata)
        citations_dict = citations_to_dict(normalized)
        if citations_dict:
            print(
                f"🔍 [Web Search Proxy] Citations: "
                f"{len(citations_dict.get('sources', []))} sources"
            )
        else:
            print(
                "⚠️ [Web Search Proxy] groundingMetadata present "
                "but normalization returned None"
            )
    else:
        print("⚠️ [Web Search Proxy] No groundingMetadata in stream")

    return text, citations_dict, grounding_metadata


# ════════════════════════════════════════════════════════════════════════════
# Legacy Parser (kept for test compatibility)
# ════════════════════════════════════════════════════════════════════════════

def _parse_gemini_response(
    response_data: Dict[str, Any],
) -> Tuple[str, Optional[Dict[str, Any]]]:
    """
    Parse a non-streaming Gemini generateContent response.
    Retained for unit test compatibility — the live path uses _consume_sse_stream.

    Args:
        response_data: Raw JSON response from the Gemini API.

    Returns:
        Tuple of (text_content, citations_dict_or_none).
    """
    candidates = response_data.get("candidates", [])
    if not candidates:
        return "", None

    candidate = candidates[0]
    content = candidate.get("content", {})
    parts = content.get("parts", [])

    text_parts: List[str] = []
    for part in parts:
        if "text" in part:
            text_parts.append(part["text"])

    text = "".join(text_parts).strip()

    grounding_metadata = candidate.get("groundingMetadata")
    citations_dict = None
    if grounding_metadata:
        normalized = normalize_gemini_grounding(grounding_metadata)
        citations_dict = citations_to_dict(normalized)
    return text, citations_dict


# ════════════════════════════════════════════════════════════════════════════
# Result Formatter
# ════════════════════════════════════════════════════════════════════════════

def format_search_result(result: Dict[str, Any]) -> str:
    """
    Format a search proxy result into a clean string for the tool response.

    This is what the main agent sees as the tool_result output.
    Citations use clean numbered format: (1), (2), (3).

    Args:
        result: Dict returned by execute_search_proxy().

    Returns:
        Formatted string with search results and clean numbered citations.
    """
    if not result.get("success"):
        error = result.get("error", "Unknown error")
        return f"[Web Search Failed] {error}"

    text = result.get("text", "")
    citations = result.get("citations")

    output_parts = [text]

    # Append clean numbered source citations as markdown links
    if citations and citations.get("sources"):
        output_parts.append("\n\nSources:")
        for source in citations["sources"]:
            idx = source.get("index", 0)
            url = source.get("url", "")
            title = source.get("title", "").strip()
            # Use title as display text; fallback to domain extraction
            display = title or _extract_domain(url) or url
            if url:
                # Markdown link: rendered as clickable <a> by frontend
                output_parts.append(f"({idx}) [{display}]({url})")
            else:
                output_parts.append(f"({idx}) {display}")

    return "\n".join(output_parts)


def _extract_domain(url: str) -> str:
    """Extract a clean domain name from a URL for display.
    
    Handles vertexaisearch redirect URLs by returning empty string
    (signals caller to use title or raw URL instead — the opaque
    redirect path cannot be decoded without following the redirect).
    """
    if not url:
        return ""
    try:
        from urllib.parse import urlparse
        parsed = urlparse(url)
        domain = parsed.hostname or ""
        # Vertexaisearch redirect URLs are opaque — can't extract real domain
        if "vertexaisearch" in domain:
            return ""
        # Strip common prefixes
        if domain.startswith("www."):
            domain = domain[4:]
        return domain
    except Exception:
        return ""


# ════════════════════════════════════════════════════════════════════════════
# Helpers
# ════════════════════════════════════════════════════════════════════════════

def _error_result(error: str, model: str) -> Dict[str, Any]:
    """Construct a standard error result dict."""
    return {
        "success": False,
        "text": "",
        "citations": None,
        "error": error,
        "model": model,
    }
