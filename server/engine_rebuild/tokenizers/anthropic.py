"""
Rebuild Tokenizers -- Anthropic Provider
=========================================
Offline approximation tokenizer for Claude models.

Anthropic does not publish an offline tokenizer for Claude.  The cl100k_base
BPE encoding (tiktoken) is the closest publicly available approximation and
is the documented industry convention for Claude token budget estimation.

Authoritative reference: Anthropic count_tokens API
  POST https://api.anthropic.com/v1/messages/count_tokens
  (Source: https://platform.claude.com/docs/en/docs/build-with-claude/token-counting
   Retrieved: 2026-04-29)

This tokenizer is the Tier-2 fallback only.  When an Anthropic API key is
available, resolve_token_count in token_counter.py uses the server-side
count_tokens endpoint (Tier-1) which is authoritative.
"""

from __future__ import annotations

from server.engine_rebuild.tokenizers._base import CL100kEncoder


class AnthropicApproximationEncoder(CL100kEncoder):
    """cl100k_base approximation encoder for Anthropic Claude models.

    Inherits the full cl100k_base implementation from CL100kEncoder.
    The class exists as a distinct type so that provider-specific introspection
    (e.g., isinstance guards or logging) can identify the Anthropic path.
    """
