"""
Rebuild Engine -- the one list of key shapes every scrubber removes
===================================================================
Three scrubbers once kept their own lists (``capabilities/key_check``,
``confinement/audit_log`` and ``gemini_client_errors``), and the lists had
drifted: one knew Google's ``AQ.`` keys, the others knew ``sk-`` and
``xai-``. This is their UNION (argonglobal review, CQ 5); each scrubber keeps
its own replacement word and imports the pattern from here.

The set is closed by a test, not by memory:
``tests/test_argonglobal_a_vertex_location.py`` proves every shape any of the
old lists caught is still caught, that each scrubber removes all of them, and
that no other shipping file under ``server/engine_rebuild`` or
``server/routes`` compiles a key pattern of its own. A new provider's key
shape is added HERE, with a sample in that test.

Scrub before any upper-casing: an upper-cased key no longer matches.
"""
from __future__ import annotations

import re

KEY_SHAPES = re.compile(
    r"sk-[A-Za-z0-9_-]{12,}"          # OpenAI, Anthropic (sk-ant-), DeepSeek
    r"|AIza[0-9A-Za-z_-]{20,}"        # Google API keys
    r"|AQ\.[0-9A-Za-z_.-]{20,}"       # Google Cloud bound API keys
    r"|xai-[A-Za-z0-9_-]{12,}"        # xAI
    r"|ghp_[A-Za-z0-9_]{20,}"         # GitHub
    r"|hf_[A-Za-z0-9]{20,}"           # Hugging Face
    r"|AKIA[A-Z0-9]{16}"              # AWS access key ids
)
# The same shapes in any case: for a field that is about to be upper-cased (a
# key with its case changed still gives most of the key away).
KEY_SHAPES_ANY_CASE = re.compile(KEY_SHAPES.pattern, re.IGNORECASE)


def scrub_key_shapes(text: str, replacement: str) -> str:
    """``text`` with every key-shaped run replaced by ``replacement``."""
    return KEY_SHAPES.sub(replacement, text or "")
