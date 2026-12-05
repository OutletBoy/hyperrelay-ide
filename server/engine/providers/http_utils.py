"""
Provider HTTP Utilities — Tool choice + retry logic
=====================================================
Extracted from ``llm_bridge.py`` in T7.1 Phase 4 Step 5.

Contents:
- ``model_supports_tool_choice()`` — Model capability check
- ``get_safe_tool_choice()`` — Provider-aware tool_choice value
- ``_urlopen_with_retry()`` — HTTP retry with exponential backoff

T7.1 Phase 4 — created 2026-03-06
"""

from __future__ import annotations

import asyncio
import importlib.util
import threading
import time
from contextlib import asynccontextmanager
import urllib.request
import urllib.error
from typing import Any, AsyncIterator, Dict, Optional, Tuple, Union

import httpx


# ════════════════════════════════════════════════════════════════════════════
# MODEL CAPABILITY REGISTRY - FUTURE-PROOF TOOL_CHOICE COMPATIBILITY
# ════════════════════════════════════════════════════════════════════════════
# Reasoning/thinking models have restrictions on tool_choice:
# - Claude with thinking: Cannot use tool_choice "any"/"required" 
# - DeepSeek Reasoner: Does not support tool_choice at all
# - OpenAI o-series (o1, o3): Reasoning models, limited tool_choice support
# - Gemini thinking: May have restrictions
#
# This registry centralizes model capability checks for easy maintenance.
# When adding new models, update the patterns below.
# ════════════════════════════════════════════════════════════════════════════

# Models that don't support ANY form of tool_choice parameter
_MODELS_NO_TOOL_CHOICE = [
    "deepseek-reasoner",      # DeepSeek R1 - no tool_choice support at all
    "deepseek-r1",            # Alias for reasoner
]

# Model name patterns that indicate reasoning/thinking capabilities
# These models may have limited tool_choice support
_REASONING_MODEL_PATTERNS = [
    "reasoner",               # DeepSeek Reasoner
    "r1",                     # DeepSeek R1, future R-series
    "thinking",               # Gemini thinking models
    "o1",                     # OpenAI o1 series
    "o3",                     # OpenAI o3 series  
    "o4",                     # Future OpenAI o-series
]

_HTTPX_CLIENTS: Dict[Tuple[int, str], httpx.AsyncClient] = {}
_HTTPX_CLIENTS_LOCK = threading.RLock()
_HTTPX_DEFAULT_LIMITS = httpx.Limits(max_connections=20, max_keepalive_connections=10, keepalive_expiry=30.0)
_HTTPX_DEFAULT_TIMEOUT = httpx.Timeout(connect=10.0, read=300.0, write=30.0, pool=30.0)
_HTTP2_DEPENDENCY_AVAILABLE = importlib.util.find_spec("h2") is not None
_HTTP2_WARNING_EMITTED = False
_HTTP2_WARNING_LOCK = threading.RLock()


def model_supports_tool_choice(provider: str, model: str, thinking_enabled: bool = False) -> bool:
    """
    Check if a model supports the tool_choice parameter.
    
    Args:
        provider: LLM provider name (anthropic, openai, google, deepseek, xai)
        model: Model name/identifier
        thinking_enabled: Whether thinking/reasoning mode is explicitly enabled
        
    Returns:
        True if tool_choice can be used, False if it should be omitted
        
    FUTURE-PROOFING:
    - Add new model patterns to _REASONING_MODEL_PATTERNS
    - Add models with no tool_choice support to _MODELS_NO_TOOL_CHOICE
    """
    model_lower = model.lower()
    provider_lower = provider.lower()
    
    # Check explicit no-support list first
    for no_support_model in _MODELS_NO_TOOL_CHOICE:
        if no_support_model in model_lower:
            return False
    
    # Check reasoning model patterns
    for pattern in _REASONING_MODEL_PATTERNS:
        if pattern in model_lower:
            # Reasoning models generally don't support forced tool_choice
            return False
    
    # Claude with thinking enabled cannot use forced tool_choice
    if provider_lower == "anthropic" and thinking_enabled:
        return False
    
    return True


def get_safe_tool_choice(provider: str, model: str, force_tool_use: bool, thinking_enabled: bool = False) -> Optional[Union[Dict[str, Any], str]]:
    """
    Get the appropriate tool_choice value for a model, or None if unsupported.
    
    Args:
        provider: LLM provider name
        model: Model name/identifier
        force_tool_use: Whether the caller wants to force tool use
        thinking_enabled: Whether thinking/reasoning mode is enabled
        
    Returns:
        - Claude format: {"type": "auto"} or {"type": "any"} or None
        - OpenAI format: "auto" or "required" or None
        - None if tool_choice should be omitted entirely
    """
    if not model_supports_tool_choice(provider, model, thinking_enabled):
        print(f"⚠️ [Tool Choice] Skipping tool_choice for {model} - not supported")
        return None
    
    provider_lower = provider.lower()
    
    # Claude uses dict format
    if provider_lower == "anthropic":
        if force_tool_use and not thinking_enabled:
            return {"type": "any"}
        return {"type": "auto"}
    
    # OpenAI/DeepSeek/XAi use string format
    if force_tool_use:
        return "required"
    return "auto"


def http2_dependency_available() -> bool:
    return _HTTP2_DEPENDENCY_AVAILABLE


def _normalize_provider_key(provider_key: str) -> str:
    return str(provider_key or "default").strip().lower() or "default"


def _get_provider_client_key(provider_key: str) -> Tuple[int, str]:
    loop = asyncio.get_running_loop()
    return id(loop), _normalize_provider_key(provider_key)


def _coerce_httpx_timeout(timeout: Optional[Union[float, httpx.Timeout]]) -> httpx.Timeout:
    if isinstance(timeout, httpx.Timeout):
        return timeout
    if isinstance(timeout, (int, float)):
        return httpx.Timeout(float(timeout))
    return _HTTPX_DEFAULT_TIMEOUT


def _http2_enabled(requested: bool) -> bool:
    global _HTTP2_WARNING_EMITTED
    if requested and not _HTTP2_DEPENDENCY_AVAILABLE:
        with _HTTP2_WARNING_LOCK:
            if not _HTTP2_WARNING_EMITTED:
                print("[HTTPX WARNING] HTTP/2 requested but the optional 'h2' dependency is not installed. Falling back to HTTP/1.1.")
                _HTTP2_WARNING_EMITTED = True
    return bool(requested and _HTTP2_DEPENDENCY_AVAILABLE)


class ProviderStreamHandle:
    def __init__(self, response: httpx.Response, stream_context: Optional[Any] = None) -> None:
        self.response = response
        self._stream_context = stream_context
        self._loop = asyncio.get_running_loop()
        self._closed = False
        self.status_code = response.status_code
        self.http_version = response.http_version
        self.headers = response.headers

    @property
    def closed(self) -> bool:
        return self._closed or self.response.is_closed

    async def _close_async(self) -> None:
        if self._closed:
            return
        self._closed = True
        if self._stream_context is not None:
            stream_context = self._stream_context
            self._stream_context = None
            await stream_context.__aexit__(None, None, None)
            return
        await self.response.aclose()

    async def aclose(self) -> None:
        await self._close_async()

    def close(self) -> None:
        if self.closed:
            return
        if self._loop.is_closed():
            self._closed = True
            return
        try:
            running_loop = asyncio.get_running_loop()
        except RuntimeError:
            running_loop = None
        if running_loop is self._loop:
            self._loop.create_task(self._close_async())
            return
        future = asyncio.run_coroutine_threadsafe(self._close_async(), self._loop)
        try:
            future.result(timeout=1.0)
        except Exception:
            pass

    async def aiter_lines(self) -> AsyncIterator[str]:
        async for line in self.response.aiter_lines():
            if self._closed:
                break
            yield line

    async def aiter_bytes(self) -> AsyncIterator[bytes]:
        async for chunk in self.response.aiter_bytes():
            if self._closed:
                break
            yield chunk

    async def aread(self) -> bytes:
        return await self.response.aread()


def get_provider_http_client(
    provider_key: str,
    *,
    timeout: Optional[Union[float, httpx.Timeout]] = None,
    limits: Optional[httpx.Limits] = None,
    verify: bool = True,
    http2: bool = True,
) -> httpx.AsyncClient:
    client_key = _get_provider_client_key(provider_key)
    with _HTTPX_CLIENTS_LOCK:
        client = _HTTPX_CLIENTS.get(client_key)
        if client is not None and not client.is_closed:
            return client
        client = httpx.AsyncClient(
            http2=_http2_enabled(http2),
            verify=verify,
            timeout=_coerce_httpx_timeout(timeout),
            limits=limits or _HTTPX_DEFAULT_LIMITS,
        )
        _HTTPX_CLIENTS[client_key] = client
        return client


async def close_provider_http_clients(
    provider_key: Optional[str] = None,
    *,
    all_loops: bool = False,
) -> None:
    """Close pooled httpx clients.

    Args:
        provider_key: Close only this provider's client, or all if ``None``.
        all_loops: If ``True``, close clients from **every** event loop
                   (used at process shutdown when the original loop is gone).
    """
    normalized = None if provider_key is None else _normalize_provider_key(provider_key)
    if all_loops:
        loop_id = None  # sentinel: match any loop
    else:
        loop_id = id(asyncio.get_running_loop())
    with _HTTPX_CLIENTS_LOCK:
        client_keys = [
            client_key
            for client_key in list(_HTTPX_CLIENTS.keys())
            if (loop_id is None or client_key[0] == loop_id)
            and (normalized is None or client_key[1] == normalized)
        ]
        clients = [_HTTPX_CLIENTS.pop(client_key) for client_key in client_keys]
    for client in clients:
        await client.aclose()


async def request_with_retry(
    *,
    provider_key: str,
    method: str,
    url: str,
    headers: Optional[Dict[str, str]] = None,
    params: Optional[Dict[str, Any]] = None,
    json_body: Any = None,
    data: Any = None,
    content: Any = None,
    timeout: Optional[Union[float, httpx.Timeout]] = None,
    max_retries: int = 2,
    retry_backoff: float = 1.0,
    retry_statuses: Tuple[int, ...] = (429,),
    verify: bool = True,
    http2: bool = True,
    follow_redirects: bool = False,
) -> httpx.Response:
    retry_delay = float(retry_backoff)
    last_error: Optional[BaseException] = None
    for attempt in range(max_retries + 1):
        client = get_provider_http_client(provider_key, timeout=timeout, verify=verify, http2=http2)
        try:
            response = await client.request(
                method,
                url,
                headers=headers,
                params=params,
                json=json_body,
                data=data,
                content=content,
                timeout=_coerce_httpx_timeout(timeout),
                follow_redirects=follow_redirects,
            )
            if response.status_code in retry_statuses and attempt < max_retries:
                print(f"[HTTPX RETRY] HTTP {response.status_code} - Retry {attempt + 1}/{max_retries} after {retry_delay:.1f}s")
                await response.aclose()
                await asyncio.sleep(retry_delay)
                retry_delay = min(retry_delay * 2, 60.0)
                continue
            return response
        except httpx.TransportError as exc:
            last_error = exc
            if attempt >= max_retries:
                raise
            print(f"[HTTPX RETRY] Transport retry {attempt + 1}/{max_retries} after {retry_delay:.1f}s: {exc}")
            await asyncio.sleep(retry_delay)
            retry_delay = min(retry_delay * 2, 60.0)
    if last_error is not None:
        raise last_error
    raise RuntimeError("request_with_retry exhausted without returning a response")


@asynccontextmanager
async def stream_request_with_retry(
    *,
    provider_key: str,
    method: str,
    url: str,
    headers: Optional[Dict[str, str]] = None,
    params: Optional[Dict[str, Any]] = None,
    json_body: Any = None,
    data: Any = None,
    content: Any = None,
    timeout: Optional[Union[float, httpx.Timeout]] = None,
    max_retries: int = 2,
    retry_backoff: float = 1.0,
    retry_statuses: Tuple[int, ...] = (429,),
    verify: bool = True,
    http2: bool = True,
    follow_redirects: bool = False,
) -> AsyncIterator[ProviderStreamHandle]:
    retry_delay = float(retry_backoff)
    response: Optional[httpx.Response] = None
    for attempt in range(max_retries + 1):
        client = get_provider_http_client(provider_key, timeout=timeout, verify=verify, http2=http2)
        stream_context = client.stream(
            method,
            url,
            headers=headers,
            params=params,
            json=json_body,
            data=data,
            content=content,
            timeout=_coerce_httpx_timeout(timeout),
            follow_redirects=follow_redirects,
        )
        try:
            response = await stream_context.__aenter__()
            if response.status_code in retry_statuses and attempt < max_retries:
                print(f"[HTTPX RETRY] HTTP {response.status_code} - Retry {attempt + 1}/{max_retries} after {retry_delay:.1f}s")
                await response.aread()
                await stream_context.__aexit__(None, None, None)
                response = None
                await asyncio.sleep(retry_delay)
                retry_delay = min(retry_delay * 2, 60.0)
                continue
            handle = ProviderStreamHandle(response, stream_context)
            try:
                yield handle
            finally:
                await handle.aclose()
            return
        except httpx.TransportError as exc:
            if response is not None:
                await response.aclose()
                response = None
            if attempt >= max_retries:
                raise
            print(f"[HTTPX RETRY] Transport retry {attempt + 1}/{max_retries} after {retry_delay:.1f}s: {exc}")
            await asyncio.sleep(retry_delay)
            retry_delay = min(retry_delay * 2, 60.0)
    raise RuntimeError("stream_request_with_retry exhausted without opening a stream")


# ════════════════════════════════════════════════════════════════════════════
# PHASE 9.4.7: EXPONENTIAL BACKOFF HELPER FOR RATE LIMITS (429 ERRORS)
# ════════════════════════════════════════════════════════════════════════════

def _urlopen_with_retry(req, context, timeout, max_retries=2):
    """
    Helper function to retry urlopen on rate limit errors (429) with exponential backoff.

    This wraps urllib.request.urlopen with industry-standard retry logic, returning
    a response object that can be used in a 'with' statement.

    Args:
        req: urllib.request.Request object
        context: SSL context
        timeout: Request timeout in seconds
        max_retries: Maximum number of retry attempts (default: 2)

    Returns:
        Response object from urlopen (can be used with 'with' statement)

    Raises:
        urllib.error.HTTPError: If max retries exceeded or non-429 error occurs
    """
    retry_delay = 1.0

    for attempt in range(max_retries + 1):
        try:
            return urllib.request.urlopen(req, context=context, timeout=timeout)
        except urllib.error.HTTPError as e:
            if e.code == 429 and attempt < max_retries:
                print(f"⏳ [Rate Limit] 429 error - Retry {attempt + 1}/{max_retries} after {retry_delay:.1f}s")
                time.sleep(retry_delay)
                retry_delay = min(retry_delay * 2, 60.0)  # Exponential backoff, max 60s
                continue
            else:
                # Non-429 error or max retries exceeded - re-raise
                raise
