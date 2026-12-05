"""
Rebuild Prompt Engine -- Build Diagnostics
==========================================
Frozen dataclasses for prompt compilation observability.  Consumed by
the Phase 10 Prompt Diff Viewer and the debug payload system.

Extracted into its own module so that both the assembler and external
consumers (routes, debug endpoints) can import diagnostics without
pulling in the full assembly pipeline.

Pure data module -- no I/O, no side effects at import time.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from typing import Any


# ---------------------------------------------------------------------------
# Whitespace normalisation for content-stable hashing
# ---------------------------------------------------------------------------
# Inline implementation (3 regex ops) rather than importing from the Stable
# engine -- keeps engine_rebuild self-contained.

_RE_TRAILING_WS = re.compile(r"[ \t]+$", re.MULTILINE)
_RE_BLANK_RUNS = re.compile(r"\n{3,}")
_RE_LINE_ENDINGS = re.compile(r"\r\n?")


def _normalize_whitespace(text: str) -> str:
    """Collapse cosmetic whitespace differences that do not affect semantics."""
    result = _RE_LINE_ENDINGS.sub("\n", text)
    result = _RE_TRAILING_WS.sub("", result)
    result = _RE_BLANK_RUNS.sub("\n\n", result)
    return result.strip()


# ---------------------------------------------------------------------------
# Section Fingerprint
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class SectionFingerprint:
    """Hash-based identity of a single prompt section for diff computation.

    Two hashes are stored:
      - ``content_hash``    -- SHA-256 of the raw content bytes.
      - ``normalized_hash`` -- SHA-256 after whitespace normalisation.
        Two sections that differ only in trailing spaces / blank-line
        density will share a ``normalized_hash`` while retaining distinct
        ``content_hash`` values.
    """

    section_name: str
    display_label: str
    content_hash: str           # SHA-256 hex digest of raw content
    normalized_hash: str        # SHA-256 hex digest of whitespace-normalised content
    token_estimate: int


# ---------------------------------------------------------------------------
# Build Diagnostics
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class BuildDiagnostics:
    """Full observability report for a compiled prompt.

    Produced by the assembler at the end of every ``compile_prompt`` call.
    Fields mirror the token-budget computation so that consumers can
    render a usage gauge without re-deriving the math.

    ``metadata`` is an extensibility slot for learning IDs, A/B variant
    tags, or any other per-build annotations.  It is intentionally a
    mutable dict on a frozen dataclass -- callers must not mutate it
    after construction.
    """

    provider: str
    model: str
    total_token_estimate: int
    content_hash: str           # SHA-256 of the fully joined prompt
    section_fingerprints: tuple[SectionFingerprint, ...]
    context_budget: int         # Model context window (tokens)
    output_budget: int          # Reserved output tokens
    safety_margin: int          # Reserved safety buffer (tokens)
    metadata: dict[str, Any] = field(default_factory=dict)


# ---------------------------------------------------------------------------
# Fingerprint factory
# ---------------------------------------------------------------------------

def _sha256(text: str) -> str:
    """Return the hex SHA-256 digest of *text* encoded as UTF-8."""
    return hashlib.sha256(text.encode("utf-8", errors="replace")).hexdigest()


# TODO(Slice-E): Replace placeholder with token_counter.count_text
# when the token counting module lands.
def _estimate_tokens(content: str, model: str) -> int:  # noqa: ARG001
    """Rough token estimate: ~4 characters per token.

    The *model* parameter is accepted but unused until Slice E wires in
    a model-aware tokeniser.
    """
    return max(len(content) // 4, 0)


def compute_fingerprint(
    name: str,
    label: str,
    content: str,
    model: str,
) -> SectionFingerprint:
    """Build a :class:`SectionFingerprint` for *content*.

    Parameters
    ----------
    name:
        Machine-readable section identifier (e.g. ``"system_rules"``).
    label:
        Human-readable display label (e.g. ``"System Rules"``).
    content:
        The raw text of the prompt section.
    model:
        Model identifier, forwarded to the token estimator.
    """
    return SectionFingerprint(
        section_name=name,
        display_label=label,
        content_hash=_sha256(content),
        normalized_hash=_sha256(_normalize_whitespace(content)),
        token_estimate=_estimate_tokens(content, model),
    )
