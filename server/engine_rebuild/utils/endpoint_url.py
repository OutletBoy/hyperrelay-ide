"""Join a provider base URL and an endpoint path, keeping the base's query.

A base URL may carry a query string the provider requires on EVERY request --
Azure OpenAI's optional ``?api-version=`` (sf-1b) is the case that ships. A
plain ``f"{base}/responses"`` would append the path AFTER the query
(``.../v1?api-version=preview/responses``), which the server reads as a
different api-version and a missing path. The path goes before the query; a
base without a query joins exactly as the f-string did.
"""
from __future__ import annotations

from urllib.parse import urlsplit, urlunsplit


def join_endpoint(base_url: str, path: str) -> str:
    """``join_endpoint("https://h/v1?api-version=x", "/responses")`` ->
    ``"https://h/v1/responses?api-version=x"``."""
    parts = urlsplit(base_url)
    if not parts.query and not parts.fragment:
        return f"{base_url}{path}"
    joined = parts.path.rstrip("/") + path
    return urlunsplit((parts.scheme, parts.netloc, joined, parts.query, ""))
