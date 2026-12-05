"""
Rebuild route -- the key a streamed turn and its tool calls send with
======================================================================
Moved out of ``engine_rebuild_stream`` (857 lines, sec-9) by keypool-a2,
plan fold 5. The send's key is bound onto the loop config, which rides the
TurnContext into every provider bridge (no process-global env var, so two
streams never see each other's key).

A send through a KEY POOL reads its key through ONE accessor,
``KeyPoolHandle.bind``: the config starts on the pool's current key and that
key's own Google Cloud project, the reply's wrapper (``key_pool_stream``)
binds each key it moves to, and every tool call is dispatched with the key
the turn is on NOW -- never the key fixed when the request was parsed. A
single-key send is bound exactly as before.
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any, Callable


def bind_turn_key(config: Any, api_key: str) -> Any:
    """``config`` carrying the send's key (and, for a pooled send, the pool's
    current key and its project)."""
    config = replace(config, api_key=api_key)
    pool = getattr(config, "key_pool", None)
    return pool.bind(config) if pool is not None else config


def pooled_dispatcher(dispatcher_fn: Callable[..., Any], pool: Any) -> Callable[..., Any]:
    """The tool dispatcher, unchanged for a single-key send; for a pooled send
    each tool call's context is re-bound to the key the turn is on now, so a
    side call (web grounding, native search) after a rotation uses the new
    key. Side calls never rotate: their key errors surface as today."""
    if pool is None:
        return dispatcher_fn

    async def dispatch(tool_use: Any, tool_ctx: Any, **kwargs: Any) -> Any:
        return await dispatcher_fn(tool_use, pool.bind(tool_ctx), **kwargs)

    return dispatch
