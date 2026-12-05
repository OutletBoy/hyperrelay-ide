"""utils package -- engine-neutral helper modules for the Rebuild engine.

This package collects pure-Python utilities that are not bound to a single
tool or pipeline stage. Modules here must remain dependency-light (stdlib
plus first-party imports only where possible) and must not import from
`server.engine_rebuild.tools.*` to avoid circular layering.
"""
from __future__ import annotations

from server.engine_rebuild.utils.credential_scrubber import (
    CREDENTIAL_SUFFIXES,
    DEFAULT_REDACTED_PLACEHOLDER,
    CredentialScrubber,
    is_credential_key,
)
from server.engine_rebuild.utils.ssrf_guard import (
    ALLOWED_SCHEMES,
    SsrfRejection,
    SsrfValidation,
    validate_outbound_url,
)

__all__ = [
    "CREDENTIAL_SUFFIXES",
    "DEFAULT_REDACTED_PLACEHOLDER",
    "CredentialScrubber",
    "is_credential_key",
    "ALLOWED_SCHEMES",
    "SsrfRejection",
    "SsrfValidation",
    "validate_outbound_url",
]
