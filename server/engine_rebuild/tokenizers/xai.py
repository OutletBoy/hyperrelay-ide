"""
Rebuild Tokenizers -- xAI (Grok) Provider
==========================================
cl100k_base approximation tokenizer for xAI Grok models.

SECTION 4.6.6.2 (i) EXCEPTION -- applied here with full justification:

  1. What is the current reference approach?
     The reference implementation uses cl100k_base as an approximation for
     all providers that lack a native tiktoken encoding path.

  2. What is suboptimal about it?
     A provider-specific offline tokenizer would yield more accurate counts,
     reducing the probability of over-budget or under-compact decisions.

  3. What is the improvement here?
     We preserve cl100k_base as an explicit, documented pin rather than a
     silent fallthrough.  The pin is named, justified, and carries a TODO
     for revisiting when xAI publishes an offline tokenizer.

  4. Why is this the best available option?
     xAI does not publish an offline tokenizer package as of 2026-04-29.
     The xAI documentation only provides a Console-based tokenizer UI and
     a live API tokenization endpoint -- neither is suitable for offline use.
     The chars-divided-by-N heuristic that was previously considered was
     dropped by the Lead Architect on 2026-04-28 because it adds complexity
     without measurable accuracy improvement over cl100k_base.
     cl100k_base is the industry-standard approximation for unknown BPE
     vocabularies and produces budget-arithmetic-acceptable counts for Grok.

Authoritative reference confirming absence of offline tokenizer:
  https://docs.x.ai/docs/key-information/consumption-and-rate-limits
  Retrieved: 2026-04-29
  Confirmed: Only Console tokenizer UI and API endpoint provided; no Python
  package or downloadable tokenizer model published.

TODO: Revisit when xAI publishes an offline tokenizer; track per quarterly
capability sweep.  Once a published package is available, replace this
module's CL100kEncoder delegation with the xAI-specific offline tokenizer
following the same pattern as deepseek.py.
"""

from __future__ import annotations

from server.engine_rebuild.tokenizers._base import CL100kEncoder


class XAIApproximationEncoder(CL100kEncoder):
    """cl100k_base approximation encoder for xAI Grok models.

    This is an explicit pin, not a silent fallthrough.  See module docstring
    for the Section 4.6.6.2 (i) exception justification.
    """
