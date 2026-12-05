"""The answer to "Check key", in plain words, from the provider's own answer.

settingslift S4 (plan ruling, LA 2026-09-23): "Check key" asks the provider
for its model list with the saved key -- the same zero-cost discovery call the
add-a-model flow makes, which also rewrites the model-list cache. When it
fails, the person is told WHY, from what the provider said:

* ``credits``  -- "This account has no credits" (HTTP 402, or a body that
  says so: Anthropic's "credit balance is too low", OpenAI's
  ``insufficient_quota``, a "billing" / "payment" / "prepay" message);
* ``invalid``  -- "This key is not valid" (HTTP 401 / 403 without a credits
  message: the provider turned the key down);
* ``network``  -- "Could not reach the provider" (no HTTP answer at all);
* ``busy``     -- a 429 that is not about credits (rate limited);
* ``other``    -- anything else: the provider's own message, shortened.

The credit words are matched on the provider's MESSAGE, not only the status,
because providers disagree on the status (Anthropic answers 400 for an empty
balance, OpenAI 429). The key is scrubbed from any provider text before it is
returned (a provider may echo it), and the text is capped.

HONEST LIMIT (named in the S4 handback): the check is a model-list call. A
provider that lists models for an account with no credits answers "ok" here;
the no-credits reason shows whenever the provider's answer says so.
"""
from __future__ import annotations

import json
import re
from typing import Any, Dict

from server.engine_rebuild.key_shapes import scrub_key_shapes

_CREDIT_MARKERS = (
    "credit balance", "credits", "insufficient_quota", "exceeded your current quota",
    "insufficient balance", "insufficient_balance", "billing", "payment required",
    "prepay", "prepayment",
)
_DETAIL_MAX = 200
NOT_REFRESHED = " The model list was not refreshed."


def _provider_message(body: str) -> str:
    """The human message inside a provider's error body, else the body."""
    text = (body or "").strip()
    try:
        data = json.loads(text)
    except (ValueError, TypeError):
        return text
    node: Any = data
    for _ in range(3):
        if isinstance(node, list) and node:
            node = node[0]
        if isinstance(node, dict) and isinstance(node.get("error"), (dict, str)):
            node = node["error"]
            continue
        break
    if isinstance(node, dict):
        return str(node.get("message") or node.get("type") or node.get("code") or text)
    return str(node)


def scrub(text: str, raw_key: str) -> str:
    """Remove the key (in any case) and anything key-shaped from ``text``."""
    out = text or ""
    if raw_key:
        out = re.sub(re.escape(raw_key), "[key]", out, flags=re.IGNORECASE)
    out = scrub_key_shapes(out, "[key]")  # the one shared list (key_shapes.py)
    out = " ".join(out.split())
    return out if len(out) <= _DETAIL_MAX else out[:_DETAIL_MAX - 3] + "..."


def classify_answer(status: int, body: str, provider: str, raw_key: str = "") -> Dict[str, Any]:
    """A failed check -> {ok: False, kind, reason, detail}. ``status`` 0 means
    no HTTP answer arrived. ``provider`` is the label a person reads."""
    who = provider or "the provider"
    detail = scrub(_provider_message(body), raw_key)
    low = (detail + " " + (body or "")).lower()
    if status == 0:
        kind, reason = "network", ("Could not reach the provider. Check the internet connection, "
                                   "then check again.")
    elif status == 402 or any(m in low for m in _CREDIT_MARKERS):
        kind, reason = "credits", ("This account has no credits. Add credits or a payment method "
                                   "with %s, then check again." % who)
    elif status in (401, 403):
        kind, reason = "invalid", ("This key is not valid. %s turned it down; get a new key from %s "
                                   "and replace this one." % (who, who))
    elif status == 429:
        kind, reason = "busy", "%s is busy (too many requests). Try again in a minute." % who
    else:
        said = (" %s said: %s" % (who, detail)) if detail else ""
        kind, reason = "other", "The check did not work (HTTP %d).%s" % (status, said)
    return {"ok": False, "kind": kind, "reason": reason + NOT_REFRESHED, "detail": detail}


def classify_exception(exc: BaseException, provider: str, raw_key: str = "") -> Dict[str, Any]:
    """Map what the discovery adapter raised to the answer above."""
    try:
        import httpx
    except ImportError:  # pragma: no cover - httpx ships with the server
        httpx = None
    if httpx is not None and isinstance(exc, httpx.HTTPStatusError):
        resp = exc.response
        try:
            body = resp.text
        except Exception:
            body = ""
        return classify_answer(resp.status_code, body[:4000], provider, raw_key)
    if httpx is not None and isinstance(exc, httpx.TransportError):
        return classify_answer(0, "", provider, raw_key)
    if isinstance(exc, (ConnectionError, TimeoutError, OSError)):
        return classify_answer(0, "", provider, raw_key)
    return {"ok": False, "kind": "other",
            "reason": "The check did not finish (%s)." % type(exc).__name__ + NOT_REFRESHED,
            "detail": ""}


def success(provider: str, count: int) -> Dict[str, Any]:
    who = provider or "The provider"
    word = "model" if count == 1 else "models"
    return {"ok": True, "kind": "ok", "models": count,
            "reason": "%s accepted this key. The model list was refreshed (%d %s)." % (who, count, word)}
