"""resolve() -- the single resolution API (spec Sec 4).

Pure computation over (agent record, L2 cache snapshot, manifest, route
facts, learned denials, floor). All I/O stays in the add/refresh path (B4)
and the bridges' refusal path (provider_field_retry); this function only
reads already-written files synchronously (live_cache, learned).

The layers, highest first (newmodels, the LA 2026-11-14, replacing the
modelsense-floor ruling): USER, LIVE, the model's own row (MANIFEST), the row
it continues (ASSUMED, ``family.assumed_key``), its route's facts (ROUTE,
``route_facts.json``), the FLOOR -- with LEARNED narrowing only what ASSUMED
or ROUTE decided (merge.py). A model released tomorrow keeps its tools, its
search, its answer length and its provider's reasoning levels on day one
(reasonday-a); a setting its provider refuses is dropped once and remembered.
"""
from __future__ import annotations

import json
import logging
import threading
from functools import lru_cache
from pathlib import Path
from typing import Any

from server.engine_rebuild.capabilities.family import match_family
from server.engine_rebuild.capabilities.floor import floor_layer
from server.engine_rebuild.capabilities.handler_gate import handler_allows_search
from server.engine_rebuild.capabilities.learned import learned_layer
from server.engine_rebuild.capabilities.live_cache import live_display_name, live_layer
from server.engine_rebuild.capabilities.manifest import (
    Manifest, load_manifest, match_manifest,
)
from server.engine_rebuild.capabilities.merge import merge_axes
from server.engine_rebuild.capabilities.profile import CapabilityProfile, Layer
from server.engine_rebuild.model_router import Provider, detect_provider

_log = logging.getLogger(__name__)

# The keyless local providers (the Provider members the record names and
# detect_provider never emits; their values are stream_request_parser's
# KEYLESS_PROVIDERS strings).
_LOCAL_PROVIDERS = frozenset({Provider.OLLAMA.value, Provider.LMSTUDIO.value,
                              Provider.OPENAI_COMPAT.value})
_VERTEX_PREFIX = "publishers/google/models/"
_VERTEX_ANTHROPIC_PREFIX = "publishers/anthropic/models/"

# Warn-once latch for the no-row announcement below (C3-D1; since newmodels
# the fact announced is "this model id has no row of its own; its settings are
# assumed from <row>", or that it runs at the floor). resolve() is hot; the
# announcement is per FACT, once per model per process.
#
# BOUNDED (C3-D1 CQ finding, 2026-07-28).  `cap_model_id` is USER-REACHABLE --
# the add-flow's manual-entry branch lets an operator type an arbitrary model
# id, and `agent_manager` resolves whatever the agent record holds -- so an
# unbounded latch grows one entry per distinct string typed, forever.  A dict
# is used rather than a set because dicts preserve insertion order, which
# makes eviction FIFO (a set's `pop()` is arbitrary).  Same shape and cap as
# `anthropic_cache_markers._ANCHOR_STATE`, the house pattern for exactly this.
#
# Keyed on the MODEL, not on the prefix row it inherited from: two different
# models inheriting from one row are two distinct facts, each needing its own
# manifest entry, so collapsing them would under-report the thing the warning
# exists to surface. The cap handles the garbage case instead. Worst case
# after eviction is ONE repeated warning -- strictly better than either a
# leak or a silenced announcement.
_PREFIX_INHERIT_WARNED: dict[str, None] = {}
_PREFIX_INHERIT_WARNED_MAX = 512
# resolve() runs on more than one thread; the warn-once eviction is guarded so
# a race never raises or warns twice (modelsense-floor attempt 3, item 6).
_WARNED_LOCK = threading.Lock()


def _first_warning(model_id: str) -> bool:
    """True the first time *model_id* is seen (and records it), bounded FIFO."""
    with _WARNED_LOCK:
        if model_id in _PREFIX_INHERIT_WARNED:
            return False
        while _PREFIX_INHERIT_WARNED and len(_PREFIX_INHERIT_WARNED) >= _PREFIX_INHERIT_WARNED_MAX:
            _PREFIX_INHERIT_WARNED.pop(next(iter(_PREFIX_INHERIT_WARNED)), None)
        _PREFIX_INHERIT_WARNED[model_id] = None
        return True


def reset_prefix_inheritance_warned() -> None:
    """Test hook: clear the prefix-inheritance warn-once latch (under the same
    lock as the eviction, so a reset never lands mid-eviction)."""
    with _WARNED_LOCK:
        _PREFIX_INHERIT_WARNED.clear()


@lru_cache(maxsize=1)
def _cached_manifest() -> Manifest:
    """Memoize the manifest read (mirrors the reference's cache-read memoization).
    load_manifest() re-reads + re-validates the JSON per call; resolution is hot,
    so cache the parsed manifest. This memo covers the MANIFEST (manifest_data.json),
    which the B4 refresh path never writes -- it writes capability_cache.json, which
    live_layer/live_display_name re-read from disk on EVERY call, so cache writes
    are picked up with NO invalidation. The memo invalidates only on process
    restart (a direct manifest edit under the Post-Deletion Maintenance Protocol
    likewise requires a restart); there is deliberately no cache-clear hook."""
    return load_manifest()


_ROUTE_FACTS_PATH = Path(__file__).parent / "route_facts.json"
# Only facts about the API itself; limits are per model.
_ROUTE_AXES = {"tool_calling": (True, False), "native_search": ("offer", "deny")}
# The provider's reasoning knob (reasonday-a, A1/A2): which field carries a
# level is a fact about the provider's API, so a model it ships tomorrow is
# sent the asked level on day one. Applied as ONE group (_route_for below).
REASONING_AXES = ("thinking_supported", "effort_supported", "thinking_adaptive",
                  "thinking_levels", "thinking_level_default", "effort_tiers")
# What a route must state to have a knob (A6); a level list and its default
# come together.
_KNOB_REQUIRED = ("thinking_supported", "effort_supported")
_KNOB_PAIRED = ("thinking_levels", "thinking_level_default")


def _words(value: Any) -> bool:
    return (isinstance(value, list) and bool(value)
            and all(isinstance(w, str) and w.strip() == w and w for w in value))


def _route_value(axis: str, value: Any, facts: dict[str, Any]) -> Any:
    """*value* as the profile holds it, or None when it is malformed."""
    if axis in _ROUTE_AXES:
        ok = value in _ROUTE_AXES[axis] and type(value) is type(_ROUTE_AXES[axis][0])
        return value if ok else None
    if axis in ("thinking_supported", "effort_supported", "thinking_adaptive"):
        return value if isinstance(value, bool) else None
    if axis in ("thinking_levels", "effort_tiers"):
        return tuple(value) if _words(value) else None
    if axis == "thinking_level_default":
        levels = facts.get("thinking_levels")
        return value if _words(levels) and value in levels else None
    return None                                   # limits and the rest: per model


def reasoning_knob_gaps(doc: Any) -> list[str]:
    """The routes in a route-facts document that neither state the reasoning
    knob (both ``_KNOB_REQUIRED`` axes, a level list only with its default)
    nor sit in ``no_reasoning_knob`` with a reason -- or do both, or are named
    there without being a route (A6). [] for a document with no routes."""
    routes = doc.get("routes") if isinstance(doc, dict) else None
    if not isinstance(routes, dict):
        return []
    no_knob = doc.get("no_reasoning_knob")
    no_knob = no_knob if isinstance(no_knob, dict) else {}
    gaps = []
    for route in sorted(set(routes) | set(no_knob)):
        facts = routes.get(route)
        facts = facts if isinstance(facts, dict) else {}
        stated = [a for a in REASONING_AXES if a in facts]
        knob = (all(a in facts for a in _KNOB_REQUIRED)
                and len([a for a in _KNOB_PAIRED if a in facts]) in (0, 2))
        reason = no_knob.get(route)
        excused = isinstance(reason, str) and bool(reason.strip())
        if route not in routes or (knob and route in no_knob) \
                or not (knob or (excused and not stated)):
            gaps.append(route)
    return gaps


def load_route_facts(path: Path | None = None) -> dict[str, dict[str, Any]]:
    """The route-facts table, {route: {axis: value}}. A missing, unreadable
    or wrong-shaped file is an empty table -- every route at the floor -- with
    one warning naming the file; never a crash. Axes outside ``_ROUTE_AXES``
    and ``REASONING_AXES``, and malformed values, are dropped; the level
    lists become tuples, as the profile holds them."""
    p = path or _ROUTE_FACTS_PATH
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
        routes = raw["routes"]
        if not isinstance(routes, dict):
            raise ValueError("routes is not an object")
    except (OSError, ValueError, KeyError, TypeError) as exc:
        _log.warning("route facts file %s could not be read (%s); every route "
                     "uses the safe floor for tools, search and reasoning", p,
                     type(exc).__name__)
        return {}
    table: dict[str, dict[str, Any]] = {}
    for route, facts in routes.items():
        if isinstance(route, str) and isinstance(facts, dict):
            row = {axis: _route_value(axis, value, facts)
                   for axis, value in facts.items()}
            table[route.strip().lower()] = {
                axis: value for axis, value in row.items() if value is not None}
    return table


@lru_cache(maxsize=1)
def _cached_route_facts() -> dict[str, dict[str, Any]]:
    """Read once per process: the file ships with the code (like the manifest)."""
    return load_route_facts()


def _route_layer(routing_provider: str, capability_family: str) -> dict[str, Any]:
    facts = _cached_route_facts()
    row = facts.get(f"{routing_provider}:{capability_family}")
    if row is None:
        row = facts.get(routing_provider, {})
    return dict(row)


def _route_for(route: dict[str, Any], *, own_row: bool, assumed: dict[str, Any],
               user: dict[str, Any], live: dict[str, Any]) -> dict[str, Any]:
    """*route* with its reasoning knob withheld, as one group, when something
    above it already decides reasoning (A2): the model's own row (even one
    silent on reasoning -- nothing changes for a model with a row), an
    assumed row that states any knob axis (the axes are coupled: a level list
    beside a Gemini 2.5 row's budget control would send a level, a 400), or
    the person or the provider's listing saying the model does not think."""
    withhold = (
        own_row
        or any(axis in assumed for axis in REASONING_AXES)
        or user.get("thinking_supported") is False
        or live.get("thinking_supported") is False
    )
    if not withhold:
        return route
    return {axis: value for axis, value in route.items() if axis not in REASONING_AXES}


def _split_providers(model_id: str, record: dict[str, Any]) -> tuple[str, str, str]:
    """(routing_provider, capability_family, capability_model_id).
    Vertex routes as vertex; capabilities key on the underlying google family
    (mirrors agent_capabilities.py:178-185 -- two fields, never collapsed).
    A Vertex-served Claude id (``publishers/anthropic/models/<id>``, any case,
    surrounding spaces ignored) is the SAME model as ``<id>``: it keys on the
    anthropic family and that id's own row (websearch S2)."""
    stripped = model_id.strip()
    if stripped.lower().startswith(_VERTEX_ANTHROPIC_PREFIX):
        return "vertex", "anthropic", stripped[len(_VERTEX_ANTHROPIC_PREFIX):]
    detected = detect_provider(model_id)
    if detected is Provider.VERTEX or model_id.startswith(_VERTEX_PREFIX):
        bare = model_id[len(_VERTEX_PREFIX):] if model_id.startswith(_VERTEX_PREFIX) else model_id
        return "vertex", "google", bare
    return detected.value, detected.value, model_id


def route_and_id(model_id: Any) -> tuple[str, str]:
    """(routing provider, the id capabilities key on) for *model_id* -- the
    key the LEARNED layer is read and written under, so a bridge recording a
    refusal and resolve() reading it can never disagree."""
    routing, _family, cap_model_id = _split_providers(
        model_id if isinstance(model_id, str) else "", {})
    return routing, cap_model_id


def _search_route_exists(routing_provider: str, capability_family: str) -> bool:
    """Whether a native search route exists for this ROUTE. On Vertex the only
    search handler is Google's own grounding, so a non-Google model served on
    Vertex (Claude) has no native search here and takes the delegate (S2)."""
    return routing_provider != "vertex" or capability_family == "google"


def resolve(
    model_id: str,
    record: dict[str, Any],
    *,
    chat_overrides: dict[str, Any] | None = None,
    relay_dir: str | None = None,
) -> CapabilityProfile:
    # A malformed id (None, a number, a list) is an unknown model: the floor,
    # never a crash (CLAUDE.md sec-4.6).
    if not isinstance(model_id, str):
        model_id = ""
    routing_provider, capability_family, cap_model_id = _split_providers(
        model_id, record or {}
    )
    raw_record_provider = (record or {}).get("provider", "")

    user = dict((record or {}).get("capability_overrides", {}) or {})
    if chat_overrides:
        user.update(chat_overrides)
    live = live_layer(cap_model_id, relay_dir=relay_dir)
    # Metadata keeps its own match rule (below). The model's OWN row (exact,
    # or the same model under a snapshot date) is the MANIFEST layer. With no
    # row of its own, a model that continues a known line, or varies a known
    # model, is ASSUMED to do what that row does (family.py; newmodels, the
    # LA 2026-11-14, replacing modelsense-floor) -- a refusal is learned and
    # narrows it (LEARNED). An older release or a new name is assumed nothing.
    # The route's facts (tools, search, the provider's reasoning knob) come
    # next, then the floor. What the
    # provider's own listing reports for THIS id (live) still wins.
    manifest = _cached_manifest()
    manifest_match = match_manifest(manifest, cap_model_id)
    family = match_family(manifest, cap_model_id)
    floor = floor_layer()
    own_axes = family.axes if family.same_model else {}
    # A model the person serves locally is its own server's, whatever its
    # name looks like (``gpt-oss:20b`` on Ollama): no cloud row is assumed
    # for it and its route is the local one (its own probe is LIVE).
    local = str(raw_record_provider or "").strip().lower()
    local = local if local in _LOCAL_PROVIDERS else ""
    assumed_axes: dict[str, Any] = {}
    if not family.same_model and family.assumed_key and not local:
        assumed_axes = dict((manifest.entries.get(family.assumed_key) or {}).get("axes", {}))

    merged, prov = merge_axes(
        user=user, live=live, manifest=own_axes, floor=floor,
        assumed=assumed_axes,
        route=_route_for(_route_layer(local or routing_provider, capability_family),
                         own_row=family.same_model, assumed=assumed_axes,
                         user=user, live=live),
        learned=learned_layer(routing_provider, cap_model_id, relay_dir=relay_dir),
        handler_search_allowed=handler_allows_search(
            capability_family, raw_record_provider=raw_record_provider
        ) and _search_route_exists(routing_provider, capability_family),
    )

    known = set(CapabilityProfile.__dataclass_fields__)
    fields = {k: v for k, v in merged.items() if k in known}

    # R5: JSON cache lists arrive raw in the tuple-typed profile fields (the L2
    # cache stores sequences as JSON arrays). Coerce list -> tuple AFTER the
    # merge, BEFORE construction, so the CapabilityProfile contract holds
    # regardless of layer source. Only the two tuple-typed WIDENABLE fields.
    for _seq_field in ("thinking_levels", "effort_tiers"):
        if isinstance(fields.get(_seq_field), list):
            fields[_seq_field] = tuple(fields[_seq_field])

    # Entry-level METADATA (not capability axes -- never merged). Each field
    # preserves the OLD getter's match semantics, which DIFFER (B3b lesson):
    #   knowledge_cutoff -> LONGEST-PREFIX (old _KNOWLEDGE_CUTOFF_MAP, deleted at
    #     B3.5-iii): read on
    #     ANY match. '' -> the view maps back to None (old return type str|None).
    #   display_name     -> EXACT-entry-only (old get_marketing_name: .get-else-
    #     echo, NO prefix fallback). Taken ONLY when the match is exact; a prefix
    #     entry's marketing name must NOT leak onto a non-exact id (else
    #     claude-opus-4-8 mislabels as "Claude Opus 4"). '' -> the view echoes id.
    meta = manifest_match.meta
    # modelsense-floor attempt 2: the cutoff is a fact about ONE model, so it
    # comes only from this model's own row (exact, or its snapshot's parent),
    # never a neighbour's. An unknown model has no stated cutoff ('' -> None).
    knowledge_cutoff = ""
    if family.same_model and family.matched_key:
        own_row = _cached_manifest().entries.get(family.matched_key) or {}
        knowledge_cutoff = own_row.get("knowledge_cutoff", "") or ""
    # C3-D1: exact is computed by match_manifest itself.  Re-deriving it here
    # by raw string comparison disagrees with normalised matching on exactly
    # the cross-spelling hits (claude-sonnet-4-5 exact-matching the dotted
    # claude-sonnet-4.5 row would have lost its exact-only display_name).
    matched_exact = manifest_match.exact

    # C3-D1 / newmodels: a model with no row of its own is never SILENT about
    # where its settings came from -- announced once per model per process.
    # Assumed: name the row (a setting the provider refuses is dropped once
    # and remembered). Not assumed (an older release, a new name): name the
    # nearest row and say the floor is used; not said when the provider's own
    # listing supplies the settings (modelsense-floor attempt 2).
    if (family.assumed_key and Layer.ASSUMED in prov.values()
            and _first_warning(cap_model_id)):
        _log.warning(
            "model %r has no manifest row of its own; its settings are "
            "assumed from %r, the known model it continues, until the "
            "provider's model list reports it or a row is added. A setting "
            "the provider refuses is dropped once and remembered. (Logged "
            "once per model per process.)",
            cap_model_id,
            family.assumed_key,
        )
    elif (family.matched_key and not family.same_model and not family.assumed_key
          and not live and _first_warning(cap_model_id)):
        _log.warning(
            "model %r has no manifest row of its own and continues no known "
            "line (an older release or a new name), so it runs at the safe "
            "floor apart from its route's facts (tools, search, the provider's "
            "reasoning knob), until the "
            "provider's model list reports it or a row is added. Its nearest "
            "known row is %r -- a different model, so nothing is taken from "
            "it. (Logged once per model per process.)",
            cap_model_id,
            family.matched_key,
        )
    #   R2: display_name = <manifest-exact> OR <live> OR "". The curated
    #     manifest-exact name stays AUTHORITATIVE (a manifest-exact id keeps its
    #     name even when live disagrees); live fills ONLY the gap for an
    #     unprofiled (non-exact) id -- the auto-populate case where a
    #     newly-released model must surface its real marketing name instead of
    #     echoing its raw id. No live entry -> "" -> the view echoes the id
    #     (unchanged). The live value is already sanitized at write time.
    display_name = (meta.get("display_name", "") or "") if matched_exact else ""
    if not display_name:
        display_name = live_display_name(cap_model_id, relay_dir=relay_dir) or ""

    return CapabilityProfile(
        model_id=model_id,
        routing_provider=routing_provider,
        capability_family=capability_family,
        provenance=prov,
        display_name=display_name,
        knowledge_cutoff=knowledge_cutoff,
        **fields,
    )
