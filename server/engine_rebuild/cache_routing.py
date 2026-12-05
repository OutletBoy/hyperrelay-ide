"""
Rebuild Engine -- Cache Routing Key
===================================
One derivation of the per-chat key that tells a provider which chat a request
belongs to, so every turn of that chat is routed to the server holding the
chat's cache (compaction slice C-10, MM2).

Where it goes on the wire (each bridge places it in its own file, sec-14):

* xAI Chat Completions (``xai_stream``) -- the ``x-grok-conv-id`` header.
* Every Responses request (``responses_stream``: OpenAI, Azure OpenAI, xAI
  Responses) -- the ``prompt_cache_key`` body field.
* Anthropic, Google, DeepSeek and the local classes get nothing: Anthropic
  caches by explicit markers, and a local server may reject an unknown field.

Vendor pages (re-read 2026-09-25):
  https://docs.x.ai/developers/advanced-api-usage/prompt-caching/maximizing-cache-hits
  https://developers.openai.com/api/docs/guides/prompt-caching
  https://learn.microsoft.com/en-us/azure/foundry/openai/how-to/prompt-caching

The key is sent on every OpenAI model, not only those before GPT-5.6. On
GPT-5.6 and later the vendor calls it "optional for separate cache
accounting": it routes nothing there, and the page places the implicit write
"at the end of the latest eligible message", so a second chat whose messages
differ would not reuse this chat's entry anyway -- a per-chat key costs
next to no reuse, keeps the rule free of any model-name list, and gives the
per-chat accounting the page describes.

The key is a digest of the chat's session id, never the id itself: the
provider learns only that two requests share a chat, and the value is a fixed
35 ASCII characters whatever the local id looks like. A compaction request
(C-3a onward) must derive its key from the CHAT's session id -- not the
``<session>:compaction`` anchor key -- so it reaches the same cached prefix.
"""

from __future__ import annotations

import hashlib

XAI_CONV_ID_HEADER: str = "x-grok-conv-id"
PROMPT_CACHE_KEY_FIELD: str = "prompt_cache_key"

_KEY_PREFIX = "hr-"
_DIGEST_HEX_CHARS = 32


def cache_routing_key(session_id: str | None) -> str | None:
    """The stable routing key for *session_id*, or None when there is no chat.

    None, empty and whitespace-only ids give None: a turn that belongs to no
    chat sends no key, rather than one shared placeholder that would pile
    every such turn onto a single cache server.
    """
    if not session_id or not session_id.strip():
        return None
    digest = hashlib.sha256(session_id.encode("utf-8", errors="replace")).hexdigest()
    return _KEY_PREFIX + digest[:_DIGEST_HEX_CHARS]
