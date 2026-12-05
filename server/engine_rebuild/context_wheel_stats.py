"""
Rebuild Engine -- Context Wheel Statistics
==========================================
The entry point behind POST /api/context/stats -- the "TOKENS 24.5K / 1M"
readout in the status bar.

WHY IT IS HERE AND NOT IN server/engine/
----------------------------------------
The wheel's figures are produced by the Stable engine's
get_comprehensive_context_stats(), which is correct but was super-quadratic in
one input shape: on a 256,000-character message it took 202 s, and the route
that calls it is live.  server/engine/ is the frozen Stable tree (sec-16), so
the fix lands here and server/routes/context.py points at this module instead.

WHAT THIS CHANGES
-----------------
The FIGURES are not recomputed here.  This module arms the linear tokenizer
(server/engine_rebuild/linear_tokenizer.py) and then delegates to the Stable
computation, so every component count, limit, percentage and report field is
produced by exactly the same code as before.  What changes is the cost of
counting tokens:

    256,000-char unbroken run, POST /api/context/stats
        before   202.557 s
        after    see docs/Master-Project-Guide/rebuild/backend/context-wheel-cost.md

Measured caveat, stated because a meter is a number people trust: the linear
path is byte-identical to the unmodified tokenizer on every realistic shape
(prose, code, minified JSON, base64, hex, digits, unicode, homogeneous and
periodic runs) and can differ by at most 2 tokens in ~4,000 (0.055%) on an
unbroken run of RANDOM characters.  Both polarities are guarded in
tests/test_wheelcost_linear_tokenizer.py.
"""

from __future__ import annotations

from typing import Any, Dict, Optional

from server.engine_rebuild.linear_tokenizer import install_linear_tokenizer


def get_comprehensive_context_stats(
    project_root: str,
    relay_dir: str,
    chat_file: str,
    model: str = "",
    chats_dir: Optional[str] = None,
) -> Dict[str, Any]:
    """Context-wheel statistics, linear in chat size.

    Same signature, same keys and same figures as the Stable engine's function
    of this name; see the module docstring for the one measured caveat.
    """
    install_linear_tokenizer()

    from server.engine_rebuild.wheel_stats import (
        get_comprehensive_context_stats as _wheel_stats,
    )

    return _wheel_stats(
        project_root=project_root,
        relay_dir=relay_dir,
        chat_file=chat_file,
        model=model,
        chats_dir=chats_dir,
    )
