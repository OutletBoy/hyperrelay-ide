"""Request self-heal -- a 400 that NAMES a setting is retried once without it.

opus55bridge D7 (modelsense). New models change what they accept. When a
provider rejects a request and its error names the one setting it refused,
HyperRelay sends the message again without that setting, remembers the drop
for that model, and tells the person in one plain line. Nothing is guessed:

* Only providers whose errors name the field take part -- Anthropic (the
  error body's ``error.message`` leads with the field path, or quotes it) and
  OpenAI (the documented ``error.param``, e.g. "an `invalid_request_error`
  with `error.param` set to `service_tier`", developers.openai.com error-codes
  guide, read 2026-09-26). Every other provider's 400 is raised unchanged.
* Only the FIRST name the error carries is considered; a later name is
  usually the suggested replacement ("use X instead") and is never dropped.
* A name that does not resolve to exactly one place in the request is not
  acted on. Fields that carry the conversation or the request's identity
  (model, messages, system, tools, ...) are never dropped. The person's
  temperature and top-p are left to ``sampling.py``, which keeps their one record.
* Exactly one retry per turn, and only if nothing has reached the person yet.
* newmodels (fix round 1): ``tools`` IS dropped -- and the refusal learned for
  the model (capabilities/learned.py) -- when the tools are on the wire only
  because an ASSUMED or ROUTE axis granted them; and a refused built-in web
  search is learned off and run through the person's search delegate. A tool
  the model's own row, its listing or the person granted is never dropped.

The ONE exception to ``max_tokens`` being protected (modelsense-floor
attempt 3): for a model whose output limit HyperRelay does not know, an
Anthropic 400 that names ``max_tokens`` and a limit BELOW the number sent
("max_tokens: 32768 > 16000, which is the maximum ...") is retried once with
``max_tokens`` lowered to that limit, and the limit is remembered for the
model. Downward only; never for a limit that is a fact about the model. An
enabled thinking budget is brought below the lowered cap (or thinking is left
off when no budget fits), on the retry and on every later request. When the
number lowered was the person's own (a Longest reply Custom number on a model
whose limit is not known), they are told once per chat in plain words
("Claude accepts at most 16,000 tokens for this model, so HyperRelay asked
for that."); a number HyperRelay chose is lowered without a word
(modelsense-floor attempt 4).

The memory is per (provider, model) and lives for the process (bounded FIFO,
the house pattern for a user-reachable key); a server restart forgets it and
the first request re-learns it the same way. Next size up: persist it beside
the capability cache.
"""
from __future__ import annotations

import copy
import json
import re
import threading
from collections.abc import AsyncGenerator, Callable
from contextlib import aclosing
from typing import Any

from server.engine_rebuild.stream_events import ModelNotice, StreamEvent, TurnError

ANTHROPIC = "anthropic"
OPENAI = "openai"

# Top-level fields that carry the conversation or the request's identity.
_PROTECTED: dict[str, frozenset[str]] = {
    ANTHROPIC: frozenset({"model", "messages", "max_tokens", "system", "tools",
                          "stream", "extra_headers"}),
    OPENAI: frozenset({"model", "input", "instructions", "tools", "stream"}),
}

_BETA = "anthropic-beta"
_LEADING_PATH = re.compile(r"^\s*([A-Za-z_][\w.\-\[\]]*)\s*:")
_QUOTED = re.compile(r"[\"'`]([A-Za-z_][\w.\-\[\]]*)[\"'`]")
_SPLIT = re.compile(r"[.\[\]]+")

# A drop is ("field", path-tuple) or ("beta", header-value).
Drop = tuple[str, Any]
# The person's temperature and top-p are never dropped or remembered here: the
# 400 is raised unchanged and sampling.send_with_sampling resends without them,
# so ONE record knows every refusal on the next turn (aimakeup-d fix round 1).
_SAMPLING: frozenset[Drop] = frozenset({("field", ("temperature",)), ("field", ("top_p",))})

# Each remembered drop keeps the value the person was last TOLD about (its
# canonical JSON), so a later request carrying a NEW value for that setting --
# the person chose something else -- is told again instead of dropped silently
# (modelsense-floor; plan "Astra review amendment").
_MEMORY: dict[tuple[str, str], list[list[Any]]] = {}
_MEMORY_MAX = 512
# (provider, model, chat, drop) -> the value that chat was last told about: a
# remembered drop is told once PER CHAT, like the reasoning-level notice.
_TOLD: dict[tuple[str, str, str, Any], str | None] = {}
# One lock for every table here: the dispatch runs on more than one thread,
# and a bounded-FIFO eviction racing another must never raise.
_LOCK = threading.RLock()
# (provider, model) -> the output limit a provider's 400 named (downward only).
_CAP_MEMORY: dict[tuple[str, str], int] = {}
_CAP_FIELD = "max_tokens"
_CAP_LIMIT = re.compile(r"^\s*max_tokens\s*:\s*(\d+)\s*>\s*(\d+)\b")
_CAP_TOLD: Drop = ("cap", _CAP_FIELD)      # the _TOLD slot of a lowered own number
# Who the person is talking to, for the lowered-limit sentence.
_VENDOR = {ANTHROPIC: "Claude", OPENAI: "OpenAI"}


def reset_self_heal_memory() -> None:
    """Test hook: forget every remembered drop and every learned limit."""
    with _LOCK:
        _MEMORY.clear()
        _CAP_MEMORY.clear()
        _TOLD.clear()


def _evict_to_fit(table: dict, key: Any) -> None:
    """Make room for *key* in a bounded FIFO table (caller holds _LOCK)."""
    while key not in table and len(table) >= _MEMORY_MAX:
        table.pop(next(iter(table)), None)


# ---------------------------------------------------------------------------
# Reading the name out of the error
# ---------------------------------------------------------------------------

def _anthropic_message(err: TurnError) -> str:
    body = getattr(err.__cause__, "body", None)
    if isinstance(body, dict):
        inner = body.get("error")
        if isinstance(inner, dict) and isinstance(inner.get("message"), str):
            return inner["message"]
    return ""


def anthropic_named_field(err: TurnError) -> str:
    """The first setting an Anthropic 400 names, or ""."""
    message = _anthropic_message(err)
    if not message:
        return ""
    lead = _LEADING_PATH.match(message)
    if lead:
        return lead.group(1)
    quoted = _QUOTED.search(message)
    return quoted.group(1) if quoted else ""


def anthropic_cap_limit(err: TurnError, sent: Any) -> int | None:
    """The output limit an Anthropic 400 names for ``max_tokens``, when it is
    a positive number BELOW *sent*; else None (never raise a cap, never guess)."""
    if not isinstance(sent, int) or isinstance(sent, bool):
        return None
    match = _CAP_LIMIT.match(_anthropic_message(err))
    if not match:
        return None
    limit = int(match.group(2))
    return limit if 0 < limit < sent else None


def _error_object(body: Any) -> dict:
    """The ``error`` object of a JSON error body, or {} (never raises)."""
    if not isinstance(body, str):
        return {}
    try:
        parsed = json.loads(body)
    except ValueError:
        return {}
    inner = parsed.get("error") if isinstance(parsed, dict) else None
    return inner if isinstance(inner, dict) else {}


def openai_named_field(err: TurnError) -> str:
    """The documented ``error.param`` of an OpenAI 400, or ""."""
    param = _error_object(getattr(err, "upstream_body", None)).get("param")
    return param if isinstance(param, str) else ""


# ---------------------------------------------------------------------------
# Finding the name in the request
# ---------------------------------------------------------------------------

def _beta_values(params: dict) -> list[str]:
    headers = params.get("extra_headers")
    raw = headers.get(_BETA, "") if isinstance(headers, dict) else ""
    return [v.strip() for v in str(raw).split(",") if v.strip()]


def _find_bare(params: dict, key: str, protected: frozenset[str]) -> list[tuple]:
    found: list[tuple] = []

    def walk(node: Any, path: tuple) -> None:
        if not isinstance(node, dict):
            return
        for k, v in node.items():
            if k == key:
                found.append(path + (k,))
            walk(v, path + (k,))

    for top, value in params.items():
        if top not in protected:
            walk(value, (top,))
    return found


def locate(params: dict, name: str, protected: frozenset[str]) -> Drop | None:
    """Where *name* sits in *params*, as a droppable place, or None."""
    if not name:
        return None
    if name in _beta_values(params):
        return ("beta", name)
    parts = tuple(p for p in _SPLIT.split(name) if p)
    if not parts or parts[0] in protected:
        return None
    if parts[0] not in params:
        if len(parts) != 1:
            return None
        hits = _find_bare(params, parts[0], protected)
        return ("field", hits[0]) if len(hits) == 1 else None
    node: Any = params
    for i, part in enumerate(parts):
        if isinstance(node, dict) and part in node:
            node = node[part]
            continue
        # "thinking.type.adaptive": the name ends in a VALUE of a type key --
        # the provider refused that kind of object, so the object goes.
        if (i == len(parts) - 1 and i >= 2 and parts[i - 1] == "type"
                and node == part):
            return ("field", parts[:i - 1])
        return None
    return ("field", parts)


def _drop(params: dict, where: Drop) -> None:
    kind, what = where
    if kind == "beta":
        headers = params.get("extra_headers")
        if not isinstance(headers, dict):
            return
        kept = [v for v in _beta_values(params) if v != what]
        if kept:
            headers[_BETA] = ",".join(kept)
        else:
            headers.pop(_BETA, None)
            if not headers:
                params.pop("extra_headers", None)
        return
    chain = [params]
    for part in what[:-1]:
        nxt = chain[-1].get(part) if isinstance(chain[-1], dict) else None
        if not isinstance(nxt, dict):
            return
        chain.append(nxt)
    chain[-1].pop(what[-1], None)
    # an object the drop emptied is removed too
    for depth in range(len(chain) - 1, 0, -1):
        if chain[depth]:
            break
        chain[depth - 1].pop(what[depth - 1], None)


# The plain words for a refused setting, by its leading path parts (first
# match wins). A setting not listed here is "one of the settings": the person
# is never shown a field name (modelsense-floor attempt 4, fix 6).
_PLAIN: tuple[tuple[tuple[str, ...], str], ...] = (
    (("output_config", "effort"), "a reasoning level"),
    (("reasoning_effort",), "a reasoning level"),
    (("reasoning",), "a reasoning level"),
    (("thinking",), "thinking"),
    (("output_config",), "an output setting"),
    (("service_tier",), "a speed setting"),
    # only ever the person's; their refusal is sampling.py's (see _SAMPLING)
    (("temperature",), "your temperature setting"),
    (("top_p",), "your top-p setting"),
    (("top_k",), "a sampling setting"),
    (("text", "verbosity"), "an answer length setting"),
    (("stop_sequences",), "stop words"),
    (("stop",), "stop words"),
)
_SOME_SETTING = ""               # the label of a setting with no plain name
_PREVIEW = "a preview feature"   # a refused beta header


def _label(name: str) -> str:
    """The plain words for the setting *name* names, or ``_SOME_SETTING``."""
    parts = tuple(p.lower() for p in _SPLIT.split(name or "") if p)
    for prefix, words in _PLAIN:
        if parts[:len(prefix)] == prefix:
            return words
    return _SOME_SETTING


def notice_text(label: str) -> str:
    what = label or "one of the settings HyperRelay sent"
    return (f"This model does not accept {what}, so HyperRelay sent your "
            "message again without it and will leave it out for this model.")


def remembered_notice_text(label: str) -> str:
    what = label or "a setting"
    return (f"This model refused {what} earlier, so HyperRelay left it out "
            "of this message too.")


def cap_notice_text(provider: str, limit: int) -> str:
    """The sentence for a reply length the person chose that was lowered to
    the limit the provider named."""
    vendor = _VENDOR.get(provider, "This provider")
    return (f"{vendor} accepts at most {limit:,} tokens for this model, so "
            "HyperRelay asked for that.")


def _value_at(params: dict, where: Drop) -> str | None:
    """The canonical JSON of what *where* would remove from *params*, or None
    when nothing is there (then nothing is removed and nothing is told)."""
    kind, what = where
    if kind == "beta":
        return json.dumps(what) if what in _beta_values(params) else None
    node: Any = params
    for part in what:
        if not isinstance(node, dict) or part not in node:
            return None
        node = node[part]
    try:
        return json.dumps(node, sort_keys=True, default=str)
    except (TypeError, ValueError):
        return repr(node)


# ---------------------------------------------------------------------------
# Memory
# ---------------------------------------------------------------------------

def _remember(provider: str, model: str, where: Drop, label: str,
              told: str | None = None, chat: str = "") -> None:
    key = (provider, model)
    with _LOCK:
        if chat:
            _evict_to_fit(_TOLD, (provider, model, chat, where))
            _TOLD[(provider, model, chat, where)] = told
        _evict_to_fit(_MEMORY, key)
        drops = _MEMORY.setdefault(key, [])
        for entry in drops:
            if entry[0] == where:
                entry[2] = told
                return
        drops.append([where, label, told])


def _news(provider: str, model: str, params: dict, chat: str = "") -> list[str]:
    """Labels of remembered drops that will remove a value the person has not
    been told about yet -- in THIS chat when there is one, else for this model;
    each is marked told as it is returned."""
    labels = []
    with _LOCK:
        for entry in list(_MEMORY.get((provider, model), ())):
            where, label, told = entry
            now = _value_at(params, where)
            if now is None:
                continue
            if chat:
                key = (provider, model, chat, where)
                if key in _TOLD and _TOLD[key] == now:
                    continue
                _evict_to_fit(_TOLD, key)
                _TOLD[key] = now
            elif now == told:
                continue
            entry[2] = now
            labels.append(label)
    return labels


def _fit_cap(params: dict, limit: int) -> None:
    """Lower ``max_tokens`` in *params* to *limit*, in place, and keep an
    enabled thinking budget valid under it (below the cap, at least the
    documented minimum) -- or leave thinking out when no budget fits. The
    nested thinking object is replaced, never edited, so a shallow copy of
    the caller's dict is enough."""
    from server.engine_rebuild.anthropic_stream import (  # local: the bridge imports us
        _MIN_THINKING_BUDGET_TOKENS as least,
    )
    params[_CAP_FIELD] = limit
    thinking = params.get("thinking")
    budget = thinking.get("budget_tokens") if isinstance(thinking, dict) else None
    if not isinstance(budget, int) or budget < limit:
        return
    if limit - 1 < least:
        params.pop("thinking", None)
    else:
        params["thinking"] = {**thinking, "budget_tokens": limit - 1}


def learned_cap(provider: str, model: str) -> int | None:
    """The output limit a provider's 400 named for *model*, or None."""
    with _LOCK:
        return _CAP_MEMORY.get((provider, model))


def _lowers(params: dict, limit: int | None) -> bool:
    sent = params.get(_CAP_FIELD)
    return (limit is not None and isinstance(sent, int) and not isinstance(sent, bool)
            and sent > limit)


def apply_remembered(provider: str, model: str, params: dict) -> dict:
    """*params* with every drop learned for this model already applied, and
    a learned output limit applied downward only (with its thinking budget
    kept valid under it)."""
    with _LOCK:
        drops = list(_MEMORY.get((provider, model)) or ())
        limit = _CAP_MEMORY.get((provider, model))
    lower = _lowers(params, limit)
    if not drops and not lower:
        return params
    healed = copy.deepcopy(params)
    for where, _label_, _told in drops or ():
        _drop(healed, where)
    if lower:
        _fit_cap(healed, limit)
    return healed


def _learn_cap(provider: str, model: str, limit: int) -> None:
    key = (provider, model)
    with _LOCK:
        _evict_to_fit(_CAP_MEMORY, key)
        _CAP_MEMORY[key] = limit


def _cap_news(provider: str, model: str, limit: int, chat: str) -> bool:
    """Whether this chat (with no chat id: this model) has not yet been told
    that the person's number is lowered to *limit*; marks it told."""
    key = (provider, model, chat, _CAP_TOLD)
    with _LOCK:
        if _TOLD.get(key) == str(limit):
            return False
        _evict_to_fit(_TOLD, key)
        _TOLD[key] = str(limit)
    return True


# ---------------------------------------------------------------------------
# Tools a provider refused: told once per chat (provider_field_retry decides)
# ---------------------------------------------------------------------------

_TOOLS_TOLD: Drop = ("tools", "learned")          # the _TOLD slot of a tools drop


def _first_in_chat(provider: str, model: str, chat: str, slot: Drop) -> bool:
    """Whether this chat (no chat: this model) has not been told about *slot*
    yet; marks it told."""
    key = (provider, model, chat, slot)
    with _LOCK:
        if key in _TOLD:
            return False
        _evict_to_fit(_TOLD, key)
        _TOLD[key] = "told"
    return True


# ---------------------------------------------------------------------------
# The runner
# ---------------------------------------------------------------------------

async def run_with_self_heal(
    *,
    provider: str,
    model: str,
    params: dict,
    attempt: Callable[[dict], AsyncGenerator[StreamEvent, None]],
    named_field: Callable[[TurnError], str],
    cap_limit: Callable[[TurnError, Any], int | None] | None = None,
    chat: str = "",
    cap_chosen: bool = False,
) -> AsyncGenerator[StreamEvent, None]:
    """Send *params* through *attempt*; on a 400 that names one droppable
    setting (and before anything was yielded), send once more without it.
    *cap_limit* is passed only for a model whose output limit is unknown: a
    400 it reads as "max_tokens above the model's limit" is retried once with
    the lower limit, and the limit is remembered. *cap_chosen*: the cap sent
    is the person's own number, so lowering it is told once per chat."""
    from server.engine_rebuild import provider_field_retry as field_retry  # it imports us
    protected = _PROTECTED[provider]
    for label in _news(provider, model, params, chat):
        yield ModelNotice(text=remembered_notice_text(label))
    unarmed = field_retry.without_learned_tools(model, params)
    if unarmed is not params:
        if _first_in_chat(provider, model, chat, _TOOLS_TOLD):
            yield ModelNotice(text=field_retry.TOOLS_REMEMBERED_TEXT)
        params = unarmed
    learned = learned_cap(provider, model)
    if cap_chosen and _lowers(params, learned) and _cap_news(provider, model, learned, chat):
        yield ModelNotice(text=cap_notice_text(provider, learned))
    params = apply_remembered(provider, model, params)
    yielded = False
    try:
        # each attempt is closed with this runner (stopall-c): a Stop that
        # closes the runner closes the provider request at once, not at GC
        async with aclosing(attempt(params)) as events:
            async for event in events:
                yielded = True
                yield event
        return
    except TurnError as err:
        if yielded or err.code != "bad_request":
            raise
        limit = cap_limit(err, params.get(_CAP_FIELD)) if cap_limit else None
        if limit is not None:
            _learn_cap(provider, model, limit)
            lowered = dict(params)
            _fit_cap(lowered, limit)
            if cap_chosen and _cap_news(provider, model, limit, chat):
                yield ModelNotice(text=cap_notice_text(provider, limit))
            async with aclosing(attempt(lowered)) as events:
                async for event in events:
                    yield event
            return
        name = named_field(err)
        unarmed = field_retry.without_refused_tools(model, name, params)
        if unarmed is not None:             # newmodels F2: a ROUTE / ASSUMED grant
            healed_tools, saved = unarmed
            _first_in_chat(provider, model, chat, _TOOLS_TOLD)
            yield ModelNotice(text=field_retry.tools_notice_text(saved))
            async with aclosing(attempt(healed_tools)) as events:
                async for event in events:
                    yield event
            return
        where = locate(params, name, protected)
        if where is None or where in _SAMPLING:
            raise   # the person's temperature / top-p: sampling.py's one record resends
    healed = copy.deepcopy(params)
    told = _value_at(params, where)
    _drop(healed, where)
    label = _PREVIEW if where[0] == "beta" else _label(name)
    _remember(provider, model, where, label, told, chat)
    yield ModelNotice(text=notice_text(label))
    async with aclosing(attempt(healed)) as events:
        async for event in events:
            yield event
