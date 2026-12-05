"""
Rebuild Engine -- Per-Agent Cognitive Capability Resolver
=========================================================
Resolves the set of cognitive controls an agent's underlying model exposes:
extended-thinking gating, reasoning-effort knob, Gemini thinking_config,
MAX-tier eligibility, and the maximum output-token budget.

The resolver is pure: as of Epic B Slice B3b it resolves the record-aware
capability profile through the ``capabilities`` layer (spec Sec 6) and composes
that with the ``effort_system`` behavioral probe into a flat dict suitable for
direct JSON serialization. The frontend gates UI controls (effort dropdown, MAX
option, thinking-budget input clamp) by reading these flags; the additive
per-axis ``provenance`` map drives the honest UI states (spec Sec 6 catch C).

No HTTP concerns, no I/O. The route handler in
``server/routes/engine_rebuild_agent_capabilities.py`` consumes the dict
this module returns.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from server.engine_rebuild.capabilities import resolve
from server.engine_rebuild.capabilities.live_cache import live_catalog
from server.engine_rebuild.capabilities.manifest import load_manifest
from server.engine_rebuild.capabilities.profile import Layer
from server.engine_rebuild.effort_system import (
    EffortLevel,
    NO_REASONING_DECLARED,
    OPENAI_REASONING_EFFORTS,
    budget_path_levels,
    resolve_effort_for_provider,
)
from server.engine_rebuild.model_router import (
    _ANTHROPIC_ALIASES,
    ModelConfig,
    Provider,
    detect_provider,
)
from server.engine_rebuild.profile_reasoning import FALLBACK_EFFORT_DEFAULT, max_runs_as_max


__all__ = [
    "AgentLookupError",
    "AgentMissingModelError",
    "get_agent_capabilities",
    "known_models",
    "model_supports_tool_calling",
    "model_supports_web_search",
    "preview_capabilities",
    "web_search_status",
]


class AgentLookupError(LookupError):
    """Raised when ``agent_id`` is not present in the active roster."""


class AgentMissingModelError(ValueError):
    """Raised when an agent record carries no ``model`` field."""


def _bare_model_id(model_id: str) -> str:
    """Strip the Vertex ``publishers/google/models/`` prefix so the capability
    resolver sees the underlying Gemini id and the WHOLE descriptor (provider,
    effort, max-tokens, max-tier, thinking) computes correctly. Mirrors
    ``vertex_url.bare_model_id`` (the established strip precedent).

    ROUTING is untouched: ``model_router.detect_provider`` still returns VERTEX
    for the original id (load-bearing in ``api_client``). This normalization is
    descriptor-layer ONLY.
    """
    prefix = "publishers/google/models/"
    return model_id[len(prefix):] if model_id.startswith(prefix) else model_id


def _normalize_provider(agent_record: dict, model_id: str) -> str:
    """Return a lowercase provider string.

    ``model_router.detect_provider`` is authoritative for routing because the
    Rebuild engine's effort + thinking resolvers branch on the Provider enum.
    The roster's ``provider`` field is used only as a fallback when detection
    yields ``UNKNOWN`` (custom or future model IDs the router has not learned
    to classify yet).
    """
    detected = detect_provider(model_id)
    if detected is not Provider.UNKNOWN:
        return detected.value
    raw = agent_record.get("provider")
    if isinstance(raw, str) and raw.strip():
        return raw.strip().lower()
    return Provider.UNKNOWN.value


def model_supports_web_search(
    model_id: str | None, agent_record: Mapping[str, Any] | None
) -> bool:
    """SINGLE SOURCE for the native-web-search capability axis (ADR-026).

    TRUE only when the model ships a native web-search handler TODAY *and* the
    agent is not a claude_code (SDK-managed) agent. Both the capability
    descriptor (``get_agent_capabilities`` -> the UI toggle gate) and the
    server-side tool-OFFERING gate (the stream parser's Layer-1 strip) consume
    this one function, so the toggle the user sees and the tool the model
    actually receives can never diverge. Re-deriving a provider list at either
    site is forbidden -- that divergence is exactly what ADR-026 prevents.

    Capable today: Anthropic + Google (native handlers) + xAI grok-4/grok-code
    family + OpenAI gpt-5.x/4.1 family (Responses-API native search, S2.5-b
    Slice 1b/Slice 2 sealed) minus claude_code.
    Incapable: DeepSeek (no API search) / grok-3/grok-3-mini (not Responses-
    capable) -- they must NOT be offered a tool whose handler errors
    ("not implemented").

    The claude_code gate keys on the RAW record ``provider`` field, NOT
    ``detect_provider(model)``: a claude_code agent's model is a Claude id, so
    detection reports ANTHROPIC and would miss it. As of B3b this is no longer a
    separate term here -- ``native_search`` is an AUTHORITATIVE axis whose merge
    consults ``handler_allows_search(capability_family, raw_record_provider)``,
    which denies claude_code by the raw record provider (spec Sec 6). The two-term
    (capable AND not claude_code) expression therefore collapses into one
    ``resolve(...).native_search`` read -- one single source (ADR-026).
    """
    if not model_id:
        return False
    try:
        return bool(resolve(model_id, agent_record or {}).native_search)
    except Exception:
        # websearch: a resolve failure is "not native", never a crash -- the
        # seat then takes the delegate or the one line naming the setting.
        return False


# The setting that turns search on for a model with none of its own (websearch S6).
_DELEGATE_SETTING = "Settings > Model providers > Web search delegate"


def web_search_status(
    model_id: str | None,
    agent_record: Mapping[str, Any] | None,
    delegate_label: str | None = None,
) -> str:
    """The model card's web-search line (websearch S6): ``native``, ``through
    <delegate>``, or ``off -- <reason and the setting>``.

    Pure: *delegate_label* is the configured delegate's display name when one
    is set and valid (the descriptor passes it, webfinish H6; ``_delegate_label``).
    A seat that cannot use a delegate (no capability row, no tool calls) reads
    "off" with its reason even when one is set -- never "through" a delegate it
    cannot reach.
    """
    record = dict(agent_record or {})
    raw_provider = str(record.get("provider") or "").strip().lower()
    if raw_provider == "claude_code":
        return ("web search: Claude Code's own -- this seat searches with Claude "
                "Code's WebSearch tool, so HyperRelay offers none of its own")
    if not isinstance(model_id, str) or not model_id.strip():
        return f"web search: off -- this seat has no model set; pick one, or set {_DELEGATE_SETTING}"
    if model_supports_web_search(model_id, record):
        try:
            family = resolve(model_id, record).capability_family
        except Exception:
            family = ""
        if family == Provider.ANTHROPIC.value:
            return "web search: native (Anthropic bills each search)"
        return "web search: native"
    try:
        profile = resolve(model_id, record)
    except Exception:
        profile = None
    # Every axis from the floor = no row of its own and no live listing.
    if profile is not None and profile.provenance and all(
            getattr(layer, "value", layer) == "floor"
            for layer in profile.provenance.values()):
        return ("web search: off -- this model has no capability row yet, so it "
                "runs at the safe floor (no tools, no search) until its row is "
                "added or its provider's model list reports it")
    if not model_supports_tool_calling(model_id, record):
        return ("web search: off -- this model cannot call tools, so it cannot "
                "search, even through a delegate")
    if delegate_label:
        return f"web search: through {delegate_label}"
    if profile is not None and profile.routing_provider == Provider.VERTEX.value \
            and profile.capability_family == Provider.ANTHROPIC.value:
        reason = "Claude on Vertex has no search route here"
    else:
        reason = "this model has no search of its own"
    return (f"web search: off -- {reason}; set {_DELEGATE_SETTING} to search "
            f"through another model")


def model_supports_tool_calling(
    model_id: str | None, agent_record: Mapping[str, Any] | None = None
) -> bool:
    """SINGLE SOURCE for the function-calling capability axis (ADR-026, NOW-scope).

    FALSE where the resolved profile's ``tool_calling`` axis says so (today the
    DeepSeek reasoner rows, ``deepseek-reasoner`` / ``deepseek-r1``, state it --
    DeepSeek's API rejects ``tools`` there) and for an empty/None model. The
    wire-side tool-DROP (``deepseek_stream._drops_tools``) reads THIS function,
    so the schema the wire drops and the delegate the parser offers agree by
    construction (reasonday-d2 retired the name-prefix tuple both used to
    read). The delegate web-search mechanism rides on the
    ACTIVE model issuing a ``web_search`` tool CALL that ``WebSearchTool.execute``
    reroutes to the configured delegate -- a model that cannot emit tool calls can
    never reach the delegate, so the stream parser gates the delegate-backed
    offering on this predicate to avoid a false promise (the tool would be
    silently dropped at the wire anyway).

    As of B3b this resolves through the capability layer: ``tool_calling`` is a
    widenable [W] axis whose seeded manifest DATA carries the optimistic-true gate
    (deepseek-reasoner/deepseek-r1 are the sole FALSE family), so this is one
    ``resolve(...).tool_calling`` read rather than a live prefix scan. The resolver
    strips the Vertex prefix internally (mirrors ``model_supports_web_search``).

    ``agent_record`` is OPTIONAL: the stream parser's delegate gate calls this
    single-arg (``stream_request_parser.py``), so the record-less call rides with
    no code change.
    """
    if not model_id:
        return False
    return resolve(model_id, agent_record or {}).tool_calling


def _delegate_label(agent_manager: Any = None) -> str | None:
    """The configured web-search delegate's display name (webfinish H6), or None
    when none is set, it is not valid, or no settings folder is open. Never
    raises: the model card reads "off" and names the setting instead."""
    try:
        from server.engine_rebuild.web_search_delegate import resolve_web_search_delegate
        from server.routes.shared_state import state

        relay = getattr(state, "relay_dir", "") or ""
        if not relay:
            return None
        manager = agent_manager if agent_manager is not None else state.get_agent_manager(relay)
        delegate = resolve_web_search_delegate(relay, manager)
        return delegate.display_name if delegate is not None else None
    except Exception:
        return None


def _config_from_profile(bare_id: str, profile: Any) -> ModelConfig:
    """ModelConfig view built from the already-resolved *profile* (overrides
    included), so ``capability_overrides.effort_tiers`` (including ``[]`` /
    ``["none"]``) governs the descriptor probe too (reasonday-d3 D1)."""
    try:
        fam_provider = Provider(profile.capability_family)
    except ValueError:
        fam_provider = Provider.UNKNOWN
    raw_tiers = tuple(str(t).strip().lower() for t in (profile.effort_tiers or ()) if str(t).strip())
    explicit_empty = profile.provenance.get("effort_tiers") is not None and len(raw_tiers) == 0
    tiers = NO_REASONING_DECLARED if explicit_empty else raw_tiers
    return ModelConfig(
        model_id=bare_id,
        provider=fam_provider,
        max_output_tokens=int(profile.max_output_tokens),
        max_output_known=profile.provenance.get("max_output_tokens", Layer.FLOOR) is not Layer.FLOOR,
        supports_thinking=bool(profile.thinking_supported),
        supports_vision=bool(profile.vision),
        supports_effort=bool(profile.effort_supported),
        context_window=int(profile.context_window),
        thinking_levels=tuple(profile.thinking_levels),
        thinking_level_default=profile.thinking_level_default,
        temperature_max=profile.temperature_max if profile.temperature_supported else None,
        supports_web_search=bool(profile.native_search),
        supports_web_search_max_uses=bool(profile.search_max_uses_supported),
        thinking_budget_control=bool(profile.thinking_budget_control),
        thinking_progress_updates=bool(profile.thinking_progress_updates),
        thinking_block_binding=bool(profile.thinking_block_binding),
        effort_tiers=tiers,
        thinking_adaptive=bool(profile.thinking_adaptive),
        vertex_location=profile.vertex_location,
    )


def effort_offer(
    config: ModelConfig, stated_default: Any, *, is_anthropic: bool,
) -> tuple[bool, bool, list[str], str]:
    """``(supports_effort, max_capable, effort_levels, effort_default)`` for one
    model from its resolved config -- the ONE reader of which effort words a
    model takes: the capability route below and the roster's Effort control
    (``roster_defaults.carried_levels``, reasonday-d4) both call it.

    The effort knob is tested by behaviour: does HIGH map to a provider-side
    reasoning_effort (grok-4 auto-reasons -> none; the gpt-5 family -> yes)?
    Not replaceable by ``effort_supported``, which is true for Google thinking
    models. A profile that declares no knob skips the probe (D1)."""
    no_knob = config.effort_tiers == NO_REASONING_DECLARED
    effort_dict = {} if no_knob else resolve_effort_for_provider(EffortLevel.HIGH, config)
    has_effort_knob = bool(effort_dict) and "reasoning_effort" in effort_dict
    supports_effort = (not no_knob) and bool(
        (is_anthropic and config.supports_thinking) or has_effort_knob
    )
    max_capable = (not no_knob) and max_runs_as_max(config)
    levels, default = _offered_effort(
        stated_default, config, is_anthropic=is_anthropic, supports_effort=supports_effort,
        max_capable=max_capable,
    )
    return supports_effort, max_capable, levels, default


def _offered_effort(
    stated_default: Any, config: ModelConfig, *, is_anthropic: bool, supports_effort: bool,
    max_capable: bool,
) -> tuple[list[str], str]:
    """(effort_levels, effort_default) for the screen from the resolved profile."""
    if not supports_effort:
        return [], ""
    if config.effort_tiers:
        listed = list(config.effort_tiers)
        levels = [w for w in OPENAI_REASONING_EFFORTS if w in listed]
        levels += [w for w in listed if w not in levels]
    elif config.provider is Provider.OPENAI:
        levels = list(budget_path_levels())
    else:
        levels = ["low", "medium", "high", "max"] if max_capable else ["low", "medium", "high"]
    if not levels:
        return [], ""
    stated = str(stated_default or "").strip().lower()
    if stated and stated in levels:
        return levels, stated
    if is_anthropic:
        if FALLBACK_EFFORT_DEFAULT in levels:
            return levels, FALLBACK_EFFORT_DEFAULT
        high_idx = OPENAI_REASONING_EFFORTS.index("high")
        below = [w for w in levels if w in OPENAI_REASONING_EFFORTS and OPENAI_REASONING_EFFORTS.index(w) < high_idx]
        return levels, (below or levels)[-1]
    if "medium" in levels:
        return levels, "medium"
    if "high" in levels:
        return levels, "high"
    return levels, levels[-1]


def _shape_capabilities(agent_id: str | None, model_id: str, record: dict,
                        agent_manager: Any = None) -> dict:
    """Shape the capability descriptor from a (model_id, record) pair.

    The SHARED half of capability serialization: ``get_agent_capabilities``
    (edit path, a real ``agent_id``) and ``preview_capabilities`` (add path,
    ``agent_id`` None) both feed it, so the add and edit views can never
    drift. The dict is the frozen route contract. The descriptor reads the
    record-aware profile (``resolve``), which carries the L1 overrides and the
    claude_code web-search deny on its search axes.
    """
    bare_id = _bare_model_id(model_id)
    profile = resolve(model_id, record)
    config = _config_from_profile(bare_id, profile)
    provider = _normalize_provider(record, bare_id)

    # Provider gating is kept exactly: extended thinking is Anthropic-only and
    # thinking_config is Google-only (a plain thinking_supported map would flip a
    # Gemini model's extended-thinking flag on, a frozen-contract break).
    is_anthropic = profile.capability_family == Provider.ANTHROPIC.value
    is_google = profile.capability_family == Provider.GOOGLE.value

    # The effort knob, its levels and default: the shared reader (effort_offer).
    supports_effort, max_capable, effort_levels, effort_default = effort_offer(
        config, profile.effort_default, is_anthropic=is_anthropic,
    )

    return {
        "agent_id": agent_id,
        "model": model_id,
        "provider": provider,
        "is_max_effort_capable": max_capable,
        "supports_extended_thinking": bool(is_anthropic and profile.thinking_supported),
        "supports_reasoning_effort": supports_effort,
        "effort_levels": effort_levels,
        "effort_default": effort_default,
        "supports_thinking_config": bool(is_google and profile.thinking_supported),
        "thinking_levels": list(profile.thinking_levels),
        "thinking_level_default": profile.thinking_level_default,
        # B3b-regression hotfix: apply the temperature honesty-gate (ADR-054 pt-5).
        # B3b's re-point changed this from config.temperature_max (the B3a-reconciled
        # view, which returns None for a strip-model) to raw profile.temperature_max
        # (2.0 floor), dropping the reconciliation -- so the descriptor reported
        # deepseek-reasoner as accepting temperature <=2.0 when it STRIPS it. Mirror
        # the ratified pattern (model_router.get_model_config:287 / _validate_parameters).
        "temperature_max": profile.temperature_max if profile.temperature_supported else None,
        "supports_web_search": model_supports_web_search(model_id, record),
        "supports_web_search_max_uses": profile.search_max_uses_supported,
        # websearch S6: the model card's plain-words line (native / off and why).
        "web_search_status": web_search_status(
            model_id, record, _delegate_label(agent_manager)),
        "max_output_tokens": int(profile.max_output_tokens),
        # Additive per-axis provenance (deciding layer per axis) -- drives the
        # honest UI states (spec Sec 6 catch C). The ONLY new key in the frozen
        # route dict; Layer is a str-Enum, serialized by value.
        "provenance": {
            axis: layer.value for axis, layer in profile.provenance.items()
        },
    }


def get_agent_capabilities(agent_id: str, agent_manager: Any) -> dict:
    """Compute the capability descriptor for ``agent_id``.

    Args:
        agent_id: Stable agent identifier from the roster.
        agent_manager: An object exposing ``get_agent(agent_id) -> dict | None``
            (typically the singleton ``AgentManager``).

    Returns:
        A dict matching the SB-5.23 capability shape. All boolean flags are
        explicit (never ``None``); ``max_output_tokens`` is always populated.
        As of B3b it additionally carries ``provenance`` -- a per-axis map of the
        deciding capability layer (``user``/``live``/``manifest``/``floor``/
        ``user_overruled``) -- the only key added to the frozen route contract.
        The shaping is shared with ``preview_capabilities`` via
        ``_shape_capabilities`` (one shape, two entry points).

    Raises:
        AgentLookupError: ``agent_id`` is unknown to the roster.
        AgentMissingModelError: agent record has no ``model`` field.
    """
    record = agent_manager.get_agent(agent_id)
    if record is None:
        raise AgentLookupError(agent_id)

    model_id = record.get("model")
    if not model_id:
        raise AgentMissingModelError(agent_id)

    return _shape_capabilities(agent_id, model_id, record, agent_manager)


def preview_capabilities(provider: str, model: str) -> dict:
    """Compute the capability descriptor for a (provider, model) pair with NO
    agent record -- the add-view's plug-and-play flow (Epic B Slice B5).

    The add view has no agent yet, so there is no roster record and no
    ``agent_id``. This builds the synthetic record the resolver needs
    (``{provider, model}`` -- the same shape ``resolve`` consumes elsewhere) and
    shapes it through the SHARED ``_shape_capabilities`` used by the edit path,
    so the add view and the edit view resolve ONE capability shape. ``agent_id``
    is ``None`` in the returned dict; a manual / unprofiled model id resolves
    through manifest/floor with provenance populated (the B5-ii manual-entry
    "unverified -- conservative defaults" case).

    Args:
        provider: The detected (or manually selected) provider string.
        model: The model id to resolve capabilities for.

    Returns:
        The capability descriptor dict, byte-identical in shape to the edit path
        save for ``agent_id`` (``None`` here) and any roster-only L1 overrides
        (a preview has none -- no agent exists yet).
    """
    record = {"provider": provider, "model": model}
    return _shape_capabilities(None, model, record)


def known_models(provider: str, relay_dir: str | None = None) -> list[dict]:
    """The KNOWN model catalog for *provider* (Epic B B5-ii-c): the MANIFEST
    unioned with the on-disk L2 LIVE catalog.

    Serves the visible pick lists wherever the LIVE model list is unavailable:
    the up-front MANUAL branch, and the detect-branch fallback for a provider
    whose live catalog is not key-enumerable (Vertex -- R10 gap-3). Two sources
    merge: a future manifest entry auto-appears in every pick list for its
    provider (R7 -- the vision's auto-populate rides the manifest for
    non-enumerable providers), and a model discovered LIVE by an earlier
    detect/refresh (the live-union fix, see the inline note) appears on a later
    manual add too; free-text ("Custom model id") stays first-class in the UI
    for brand-new ids neither source has seen.

    Selection rule (R10 -- the BEHAVIORAL contract; the oracle, not the mechanism):
    enumerate manifest entries and KEEP a concrete, offerable model id -- one that
      * is NOT a family stem (a matching key ending ``-``: ``claude-``/``gemini-``/
        ``gpt-``/``o4-``/``deepseek-`` -- internal longest-prefix artifacts, not ids),
      * is NOT a bare provider alias (``opus``/``sonnet``/``haiku``/``default`` --
        the canonical ``model_router._ANTHROPIC_ALIASES`` set; the ``default``
        fallback entry is a member, so this one test covers the R10 'default' skip
        too), and
      * attributes to a KNOWN provider via ``detect_provider`` (an UNKNOWN
        attribution is unroutable -- never offered; defensive, and it is where a
        genuinely-unroutable future entry would fall out).

    DISPATCH-MECHANISM NOTE (verified at source): R10 phrased the noise filter as
    "exclude ids that detect UNKNOWN". That alone is INSUFFICIENT -- ``opus``/
    ``haiku``/``sonnet``/``default`` detect ANTHROPIC (via ``_ANTHROPIC_ALIASES``),
    not UNKNOWN, so they would otherwise survive into the anthropic list. Excluding
    the canonical alias set is the root-cause-correct way to deliver R10's stated
    behavioral requirement ("opus/haiku/default appear in NO list"); the UNKNOWN
    exclusion is retained as the defensive backstop it was meant to be.

    ``provider=vertex`` maps to the GOOGLE family: a Vertex key serves Gemini
    models, so the vertex pick list is the google list (mirrors the capability
    layer's vertex->google descriptor split). Returns ``[{"model_id",
    "display_name"}]`` sorted by ``model_id``; ``display_name`` is the entry's meta
    label when present else ``""`` (the client shows the id). A provider with no
    manifest entries returns ``[]`` -- honest, never a fabricated catalog.

    Local-only: reads the in-repo manifest + the on-disk L2 live catalog
    (the live-union fix -- see the inline note), no network, no roster. The route handler
    (``server/routes/engine_rebuild_agent_capabilities.py``) stays thin over it.
    """
    target = (provider or "").strip().lower()
    if not target:
        return []
    if target == Provider.VERTEX.value:
        target = Provider.GOOGLE.value  # a Vertex key serves the google family

    manifest = load_manifest()
    by_id: dict[str, str] = {}
    for key, entry in manifest.entries.items():
        if key.endswith("-"):                      # family stem -- not an id
            continue
        if key.strip().lower() in _ANTHROPIC_ALIASES:  # bare alias / 'default'
            continue
        prov = detect_provider(key)
        if prov is Provider.UNKNOWN:               # unroutable -- never offered
            continue
        if prov.value != target:
            continue
        if entry.get("retired"):                   # the vendor retired it: the row
            continue                               # still resolves, never offered
        by_id[key] = entry.get("display_name") or ""

    # LIVE-UNION (B5-ii-c fix, LA live-caught 2026-07-11): a model discovered
    # LIVE by an earlier detect/refresh (e.g. a day-one grok release) lives in
    # the L2 cache -- it MUST appear in the pick list for its provider on a
    # later manual add, else the user who just saw it auto-populate is told to
    # type it (the R12-forbidden path). Same filters as the manifest arm
    # (attribution via detect_provider; stems/aliases can't occur as cache keys
    # but UNKNOWN attribution is still excluded). The curated manifest
    # display_name wins when both exist and it is non-empty; the live name
    # (sanitized at write time) fills the gap otherwise.
    for model_id, live_name in live_catalog(relay_dir=relay_dir).items():
        if not model_id or detect_provider(model_id).value != target:
            continue
        if model_id not in by_id or not by_id[model_id]:
            by_id[model_id] = by_id.get(model_id) or live_name or ""

    out = [{"model_id": k, "display_name": v} for k, v in by_id.items()]
    out.sort(key=lambda m: m["model_id"])
    return out
