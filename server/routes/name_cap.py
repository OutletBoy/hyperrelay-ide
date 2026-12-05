"""modelname-b -- the 60-character cap on a name a person types in Settings.

One rule for every save route that takes a name (a model's display name in
``agents.py``, a saved key's name in ``agent_keys.py``, a key pool's name and
the names of its keys in ``agent_key_pools.py``): a name longer than the cap
is REFUSED in plain words, never cut behind the person's back. The page's
fields stop at the same number (``NAME_CAP`` in
``js/components/settings/settings-dialog-fields.js``; the parity is pinned by
``tests/test_modelname_cap.py``).

The cap is the key store's own ``MAX_NAME`` -- one number, not two. Characters
are counted, not bytes, on the name as it is saved (spaces around it dropped,
runs of spaces as one). Names saved before the cap still load as they are.

Plan: docs/PLANS/ide-chat-experience/2026-10-29-modelname-every-reply-names-its-model.md
"""
from __future__ import annotations

from typing import Any, Dict, Optional, Tuple

from server.api_key_store import MAX_NAME as NAME_CAP


def name_refusal(value: Any) -> str:
    """The sentence refusing ``value``, or ``""`` when it fits (or is not a
    name at all -- the route's own checks answer that)."""
    if not isinstance(value, str):
        return ""
    count = len(" ".join(value.split()))
    if count <= NAME_CAP:
        return ""
    return "Names can be up to %d characters -- this one is %d." % (NAME_CAP, count)


def refuse_long_names(body: Any, *fields: str) -> Optional[Tuple[int, Dict[str, Any]]]:
    """``(400, {error, field})`` for the first named field that is too long, else None."""
    if not isinstance(body, dict):
        return None
    for field in fields:
        why = name_refusal(body.get(field))
        if why:
            return 400, {"error": why, "field": field}
    return None
