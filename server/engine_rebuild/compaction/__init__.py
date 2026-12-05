"""Compaction for the Rebuild engine (the compaction spec's one package).

Slice C-0 ships ``prompt``: the v2 compaction instruction and
``build_instruction``. Slice C-1 ships ``budget`` (K2's arithmetic, the
provider-anchored count, attachments by each provider's rule, the
cache-change table) and ``state`` (per-chat persisted state beside the chat
file). Slice C-2 ships ``record``: the structured compaction record written
into the chat file after the range it replaces, the projection the
LLM-facing history read sends, and the card's Undo. Other slices add
``cut``, ``request``, ``checks``, ``engine`` and the native path.
"""

from server.engine_rebuild.compaction import budget, prompt, record, state

__all__ = ["budget", "prompt", "record", "state"]
