"""
Rebuild Prompt Engine -- Constants Catalog
==========================================
Single source of truth for all compile-time and runtime constants used by the
Rebuild prompt engine modules.  This is the leaf dependency in the module graph:
every other Rebuild module imports from here, nothing imports from elsewhere.

Pure data module -- no I/O, no side effects at import time, no imports of other
engine_rebuild modules.
"""

from __future__ import annotations


# ============================================================================
# CACHE PARTITION BOUNDARY
# ============================================================================
# The CACHE_PARTITION_BOUNDARY sentinel was RETIRED at C1 (prompt cache
# partition).  It marked the static/dynamic seam by inserting a literal string
# into the segment array, which meant the marker itself was sent to every
# provider as system-prompt text (fixed defensively at cd8e3330 by stripping it
# at the wire seam).  The partition is now METADATA -- `PromptPayload.
# cache_breakpoints` carries segment indices and nothing is inserted into the
# prompt -- so both the sentinel and its strip are gone rather than patched.


# Conservative fallback context window. NOTE: unreferenced since B3.5-i re-pointed
# get_context_window to a capability-layer view; retained pending a separate
# dead-constant sweep (out of the B3.5-iii enumerated deletion set).
_DEFAULT_CONTEXT_WINDOW: int = 128_000


# ============================================================================
# LOOKUP FUNCTIONS
# ============================================================================

_VERTEX_MODEL_PREFIX: str = "publishers/google/models/"


def _strip_vertex_prefix(model_id: str) -> str:
    """Strip the Vertex ``publishers/google/models/`` prefix so a Vertex-routed
    Gemini id resolves capability off its bare family, identically to its bare
    form. Non-Vertex ids pass through untouched.

    Mirrors ``agent_capabilities._bare_model_id`` (the established descriptor-layer
    strip precedent). Inlined here rather than imported because ``catalog`` is the
    leaf dependency in the module graph -- importing ``agent_capabilities`` would
    create a cycle (catalog -> agent_capabilities -> model_router -> catalog).
    """
    if model_id.startswith(_VERTEX_MODEL_PREFIX):
        return model_id[len(_VERTEX_MODEL_PREFIX):]
    return model_id


def get_knowledge_cutoff(model_id: str) -> str | None:
    """Return the training data cutoff date string, or None if unknown.

    B3.5-i: a VIEW over the capability layer (``resolve()``). Longest-prefix
    matching + Vertex-strip are now the layer's (the manifest matches
    exact-then-longest-prefix on the bare id). B3.5-iii: the old
    ``_KNOWLEDGE_CUTOFF_MAP`` table is DELETED. ``''`` -> None preserves the old
    return type.
    """
    if not model_id:
        return None
    from server.engine_rebuild.capabilities import resolve  # local: avoid import cycle
    return resolve(model_id, {"model": model_id}).knowledge_cutoff or None


def get_marketing_name(model_id: str) -> str:
    """Return the human-readable marketing name for a model.

    B3.5-i: a VIEW over the capability layer. Echoes the model_id when the model
    is not an EXACT manifest entry -- the old exact-``.get``-else-echo semantics
    (NO prefix fallback) preserved via the resolver's exact-only ``display_name``
    gate. B3.5-iii: the old ``MODEL_PROFILES`` table is DELETED (that exact-only
    ``display_name`` gate is now the sole source). The echo fallback
    strips the Vertex prefix, mirroring the OLD getter (which called
    ``_strip_vertex_prefix`` BEFORE the template echo) -- so an unprofiled Vertex
    id echoes the BARE id, not ``publishers/google/models/...`` (B3.5-i CQ fix:
    the raw-``model_id`` fallback leaked the prefix for non-exact Vertex ids, the
    exact plug-and-play-unprofiled-model class the spine serves).
    """
    from server.engine_rebuild.capabilities import resolve  # local: avoid import cycle
    return resolve(model_id, {"model": model_id}).display_name or _strip_vertex_prefix(model_id)


def get_context_window(model_id: str) -> int:
    """Return the context window size in tokens for a model.

    B3.5-i (R3 delta-1, LA-ratified Option A -- adopt-layer): a VIEW over the
    capability layer. DROPS the old exact-else-FLAT-128000 fallback and returns
    the family-widened layer value; unknown ids fall to the layer FLOOR (also
    128 000). Raises compaction thresholds on wide-window models -- the intended
    fix (heals the post-B3a split where get_model_config already reported the
    true window).
    """
    from server.engine_rebuild.capabilities import resolve  # local: avoid import cycle
    return resolve(model_id, {"model": model_id}).context_window


# ============================================================================
# TOOL RESULT SIZE LIMITS
# ============================================================================
# Upper bounds enforced when truncating tool results before injection into the
# prompt.  Values chosen to stay well within provider payload limits while
# preserving useful output.

MAX_TOOL_RESULT_CHARS: int = 30_000
MAX_IMAGE_PIXELS: int = 1_568 * 1_568   # ~2.46M pixels (1568x1568 max dimension)
MAX_PDF_PAGES: int = 20


# ============================================================================
# TOKEN BUDGET THRESHOLDS
# ============================================================================
# Ratios of context window usage that trigger progressive actions.
# Sourced from Stable engine token_counter.py thresholds.

TOKEN_MICROCOMPACT_RATIO: float = 0.65    # Trigger between-turns redundant-tool-result collapse
TOKEN_WARNING_RATIO: float = 0.75     # Inject a system-level usage warning
TOKEN_COMPACT_RATIO: float = 0.85     # Trigger automatic summarization
TOKEN_CRITICAL_RATIO: float = 0.95    # Force immediate truncation


# ============================================================================
# DEFAULT PROMPT TEMPLATES
# ============================================================================

LEAN_AGENT_PROMPT: str = (
    "Operate as a task-focused worker within HyperRelay's multi-model IDE "
    "environment. Execute the requested work from start to finish, making "
    "full use of every tool at your disposal. Deliver results as a tight "
    "summary -- what changed, what was discovered, and any unresolved "
    "items -- since your output will be relayed directly to the end user."
)

BARE_MODE_TEMPLATE: str = (
    "You are HyperRelay, a multi-model agentic IDE.\n\n"
    "CWD: {cwd}\n"
    "Date: {date}"
)
