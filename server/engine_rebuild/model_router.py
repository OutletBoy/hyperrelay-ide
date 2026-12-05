"""
Rebuild Engine -- Model Routing & Capability Resolution
========================================================
Given a model ID, determines provider, capabilities, and routing suitability.
Given a task type, selects the appropriate model.  All functions pure -- no I/O.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum


# ---------------------------------------------------------------------------
# Provider enum
# ---------------------------------------------------------------------------

class Provider(str, Enum):
    ANTHROPIC = "anthropic"
    OPENAI = "openai"
    GOOGLE = "google"
    DEEPSEEK = "deepseek"
    XAI = "xai"
    BEDROCK = "bedrock"
    VERTEX = "vertex"
    # Local (keyless) provider classes -- served by the OpenAI-compat wire
    # (openai_stream) with the agent's base_url. detect_provider NEVER emits
    # these (local ids shape-detect UNKNOWN), so the parser overrides the
    # resolved config's provider from the RAW record for these classes; the
    # member .value equals the KEYLESS_PROVIDERS string (single source). B6-a1.
    OLLAMA = "ollama"
    LMSTUDIO = "lmstudio"
    OPENAI_COMPAT = "openai_compat"
    UNKNOWN = "unknown"


# ---------------------------------------------------------------------------
# Capability descriptor
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class ModelConfig:
    """Immutable capability record.  context_window and thinking/vision are
    populated from catalog lookups; max_output_tokens and supports_effort are
    routing-specific fields the catalog does not cover."""
    model_id: str
    provider: Provider
    max_output_tokens: int
    supports_thinking: bool
    supports_vision: bool
    supports_effort: bool
    context_window: int
    # Per-model Gemini 3.x categorical thinkingLevel availability (verified
    # 2026-05-29). Defaulted so external/legacy constructors that predate these
    # fields keep working (no-regression); get_model_config always populates
    # them explicitly.
    thinking_levels: tuple[str, ...] = ()
    thinking_level_default: str = ""
    # Per-provider maximum sampling temperature (verified 2026-05-30; S2c-ii spec §25).
    # None = temperature is ignored/stripped (deepseek-reasoner) -> honest-gate hide.
    # Trailing default so external/legacy constructors that predate this field keep
    # working (no-regression); get_model_config always populates it explicitly.
    temperature_max: float | None = 2.0
    # Per-model native web-search availability (S2.5 spec Section 3 matrix; verified
    # 2026-05-30). TRUE only where the provider API supports native search AND a Rebuild
    # handler delivers it (web_search.py _PROVIDER_HANDLERS) -- honest gate. A comment is
    # not a handler. supports_web_search_max_uses is the SECOND axis: whether the model's
    # native search honors a per-request search cap. Trailing defaults (no-regression for
    # legacy constructors); get_model_config always sets them explicitly.
    supports_web_search: bool = False
    supports_web_search_max_uses: bool = False
    # Whether this model accepts a MANUAL thinking budget --
    # ``thinking={"type": "enabled", "budget_tokens": N}``.  Models that do not
    # reject that shape with a 400 and want ``thinking={"type": "adaptive"}``
    # plus ``output_config.effort`` instead (verified against the provider's
    # per-model thinking table 2026-07-28).  The wire reads THIS field to decide
    # which shape to build; without it the bridge cannot ask and every model got
    # whichever shape the ThinkingSpec happened to name.
    #
    # DEFAULT False, and the direction is deliberate: a constructor that omits
    # the axis routes through the wire's gate (substitute adaptive -- safe),
    # where True would route it straight to the shape the current flagships
    # reject. Defaulting to the broken path is the failure this field removes.
    # get_model_config always populates it explicitly.
    thinking_budget_control: bool = False
    # Whether this model returns the notes it writes between tool calls as
    # progress-update ``thinking`` blocks (readable only when the request sets
    # ``thinking.display = "updates"``). Default False: a model that does not
    # declare it keeps the request and stream it had before (opus55bridge-b).
    thinking_progress_updates: bool = False
    # Whether the provider checks a replayed thinking block against the prefix
    # it was produced after, and 400s on an edit unless the request asks to
    # drop the block instead (opus55bridge-c). Default False: a model that does
    # not declare it keeps the request it had before.
    thinking_block_binding: bool = False
    # The reasoning levels this model accepts on the OpenAI Responses wire
    # (``reasoning.effort``), from the profile's ``effort_tiers`` axis, in the
    # provider's own words. Default (): a model that declares none sends no
    # asked level unless it already reasons (responseseffort).
    effort_tiers: tuple[str, ...] = ()
    # Whether the model takes ``thinking={"type": "adaptive"}`` (the profile's
    # ``thinking_adaptive`` axis). The Anthropic beta-header gate reads it: an
    # adaptive model interleaves thinking natively and is never sent the old
    # interleaved-thinking beta (opus55bridge D7). Default False: a
    # constructor that omits it keeps the header decision it had before.
    thinking_adaptive: bool = False
    # Where Google Cloud (Vertex) serves this model, from the profile's
    # ``vertex_location`` axis ("" = no row: the project-less URL). The one
    # Vertex URL builder (vertex_url) reads it (argonglobal).
    vertex_location: str = ""
    # REQUEST-scoped, like the reply cap the parser writes into
    # max_output_tokens: the reasoning word this request's body asked for,
    # as sent (recognised or not), so a changed or dropped level is always
    # reported. Set by the parser for OpenAI only; "" = nothing asked.
    # get_model_config never sets it (responseseffort addendum F1).
    effort_asked: str = ""
    # Whether ``max_output_tokens`` is a FACT about this model (its own row,
    # the provider's listing, or the person's own choice) rather than the safe
    # floor's placeholder. An unknown limit is never sent as a small cap
    # (``request_output_cap``). Default True: a constructor that states a
    # number is taken at its word, as before (modelsense-floor addendum 1).
    max_output_known: bool = True
    # REQUEST-scoped, set by the parser (roster_defaults.apply_longest_reply):
    # the cap is the person's own Longest reply number on a model whose limit
    # HyperRelay does not know, so the provider may name a lower ceiling; a
    # number lowered to it is told to the person once per chat
    # (request_self_heal, modelsense-floor attempt 4).
    max_output_chosen: bool = False
    # REQUEST-scoped, set by the parser (reasoning_notice.note_picked_level):
    # the reasoning level the person saved or sent ("" = none), and a key
    # unique to this request. stream_api_call compares the level with what the
    # request really carries and tells the person once per chat -- or, with no
    # chat id, once per message via notice_key (modelsense-floor addendum 2).
    effort_picked: str = ""
    notice_key: str = field(default="", compare=False)
    # The profile's ``effort_default`` (the level a depth-control model runs
    # at when nothing is saved) and ``interleaved_beta_unneeded`` (the
    # interleaved-thinking beta header does nothing for this model), copied so
    # the config in hand answers profile_reasoning and a caller's changed
    # config is honoured (modelcfgaxes). Defaults "" and None mean "ask the
    # profile": a legacy constructor that names neither answers as before.
    # get_model_config always populates both.
    effort_default: str = ""
    interleaved_beta_unneeded: bool | None = None

    def output_cap(self, *, required: bool = False) -> int | None:
        """``request_output_cap(self, required=...)`` -- the cap a bridge sends."""
        return request_output_cap(self, required=required)

    def output_cap_field(self, name: str, *, required: bool = False) -> dict[str, int]:
        """``{name: cap}`` to splat into a request body, or ``{}`` when the
        limit is unknown and the wire does not require one."""
        cap = request_output_cap(self, required=required)
        return {} if cap is None else {name: cap}


# An unknown output limit is never sent as the floor's small number: a model
# that reasons (hidden reasoning counts against the same budget, and whether
# an unknown model reasons is not known) would spend it all before answering.
# Where a cap must be sent, it is at least this reasoning-sized budget (the
# B6 live-smoke value, first used for local models in openai_stream).
REASONING_OUTPUT_FLOOR = 32_768


def request_output_cap(config: ModelConfig, *, required: bool = False) -> int | None:
    """The output cap one request sends. A known limit is sent verbatim. An
    UNKNOWN limit is omitted (None: the provider's own default applies), or,
    where the wire must carry a value (*required*: the Anthropic Messages API;
    local servers whose own default can be tiny), raised to
    ``REASONING_OUTPUT_FLOOR`` -- never the floor's small placeholder. A
    config object without ``max_output_known`` counts as known."""
    if getattr(config, "max_output_known", True):
        return config.max_output_tokens
    return max(config.max_output_tokens, REASONING_OUTPUT_FLOOR) if required else None


# ---------------------------------------------------------------------------
# Provider detection
# ---------------------------------------------------------------------------

_PROVIDER_PREFIXES: tuple[tuple[str, Provider], ...] = (
    ("claude-", Provider.ANTHROPIC),
    ("gpt-", Provider.OPENAI),
    ("o1-", Provider.OPENAI), ("o1", Provider.OPENAI),
    ("o3-", Provider.OPENAI), ("o3", Provider.OPENAI),
    ("o4-", Provider.OPENAI),
    ("gemini-", Provider.GOOGLE), ("gemini", Provider.GOOGLE),
    ("deepseek-", Provider.DEEPSEEK),
    ("grok-", Provider.XAI), ("grok", Provider.XAI),
)

_ANTHROPIC_ALIASES: frozenset[str] = frozenset({"opus", "sonnet", "haiku", "default"})


def detect_provider(model_id: str) -> Provider:
    """Parse model ID to identify provider.  Never raises on unknown input."""
    if not model_id:
        return Provider.UNKNOWN
    mid = model_id.strip().lower()

    if mid in _ANTHROPIC_ALIASES:
        return Provider.ANTHROPIC
    if mid.startswith("arn:aws:bedrock:"):
        return Provider.BEDROCK
    if mid.startswith("publishers/"):
        return Provider.VERTEX

    for prefix, prov in _PROVIDER_PREFIXES:
        if mid.startswith(prefix):
            return prov
    return Provider.UNKNOWN


# ---------------------------------------------------------------------------
# Config builder
# ---------------------------------------------------------------------------

def get_model_config(model_id: str) -> ModelConfig:
    """Build a ModelConfig for any model ID.

    B3a: a VIEW over the capability layer (record-less resolution -- no L1
    overrides, no raw-record-provider context; record-aware callers use
    capabilities.resolve directly). ModelConfig remains the frozen interface.
    B3.5-iii: the old prefix resolvers this view superseded are DELETED -- the
    capability layer is now the single source of truth.

    ModelConfig's old schema carries temperature_max=None to mean "temperature
    is stripped/ignored" (deepseek-reasoner). The richer capability schema splits
    that into temperature_supported=False + a floor temperature_max; the view
    reconciles back to None so every old-schema consumer sees identical semantics
    (frozen-oracle parity, ADR-054 class-5).

    WHICH LAYERS A SAFETY GATE READ FROM THIS VIEW RESOLVES THROUGH (C2-T).
    This view is RECORD-LESS: it synthesizes a minimal record carrying no
    ``capability_overrides`` and passes no ``chat_overrides``, so the merge sees
    an EMPTY USER LAYER and decides through LIVE -> MANIFEST -> FLOOR only.
    That was previously incidental; it is now load-bearing and deliberate,
    because ``thinking_budget_control`` gates which thinking shape reaches the
    Anthropic wire and the axis is WIDENABLE (USER merges FIRST, so a user
    declaration would beat the manifest). The failure is asymmetric: a user
    declaring TRUE where the provider says false produces a hard 400 and
    defeats the gate, while a user declaring FALSE where it is true merely
    falls back to adaptive and works. A safety gate must therefore not be
    widenable by the layer with the least information -- the same call
    ``cache_policy.resolve_cache_min_tokens`` made explicitly for the same axis
    class one slice earlier.

    Threading overrides into this view would hand a user declaration to that
    gate. If a future slice needs record-aware capabilities at the wire, it must
    re-decide this axis explicitly rather than inherit the widening.
    Pinned by tests/sprint_cache/test_c2t_thinking_capability_gate.py::
    test_the_gate_is_not_overridable_by_a_user_declaration.
    """
    from server.engine_rebuild.capabilities import resolve  # local: leaf->spine
    from server.engine_rebuild.capabilities.profile import Layer  # local: leaf->spine

    provider = detect_provider(model_id)
    p = resolve(model_id, {"provider": provider.value, "model": model_id})
    return ModelConfig(
        model_id=model_id,
        provider=provider,
        max_output_tokens=p.max_output_tokens,
        max_output_known=p.provenance.get("max_output_tokens", Layer.FLOOR) is not Layer.FLOOR,
        supports_thinking=p.thinking_supported,
        supports_vision=p.vision,
        supports_effort=p.effort_supported,
        context_window=p.context_window,
        thinking_levels=tuple(p.thinking_levels),
        thinking_level_default=p.thinking_level_default,
        temperature_max=p.temperature_max if p.temperature_supported else None,
        supports_web_search=p.native_search,
        supports_web_search_max_uses=p.search_max_uses_supported,
        thinking_budget_control=p.thinking_budget_control,
        thinking_progress_updates=p.thinking_progress_updates,
        thinking_block_binding=p.thinking_block_binding,
        effort_tiers=tuple(p.effort_tiers),
        thinking_adaptive=p.thinking_adaptive,
        vertex_location=p.vertex_location,
        effort_default=str(p.effort_default or ""),
        interleaved_beta_unneeded=bool(p.interleaved_beta_unneeded),
    )


# ---------------------------------------------------------------------------
# Responses-API web-search capability gate (S2.5-b)
# ---------------------------------------------------------------------------

def model_web_search_capable(model_id: str, provider: Provider) -> bool:
    """True if this exact model does native web search VIA THE RESPONSES API.

    B3.5-ii/-iii: a VIEW over the capability layer's ``search_via_responses_api``
    axis (ADR-026 single-source-of-truth -- the OFFERING gate and this ROUTING
    gate read the SAME resolution). The old
    ``_XAI_/_OPENAI_RESPONSES_SEARCH_PREFIXES`` prefix tuples are DELETED
    (B3.5-iii); the manifest seeds ``search_via_responses_api`` per profiled
    entry from that same prefix truth, so this view reproduces the old gate
    bit-identically over the whole domain.

    Scope stays Responses-API-specific by design. Anthropic and Google DO native
    web search, but through their OWN native handlers -- never the Responses API.
    They resolve False here SOLELY because the manifest never seeds
    ``search_via_responses_api`` for the claude-/gemini- stems -- NOT because the
    search handler-gate denies them. The handler gate INCLUDES anthropic+google
    (they ship native handlers), so it ALLOWS them: the routing axis is UNGUARDED
    for those families, and a direct-manifest editor must NEVER seed
    ``search_via_responses_api`` on a claude-/gemini- stem (nothing would catch
    it; it would wrongly route native-search providers to /v1/responses -- see
    capabilities.md's unguarded-axis rule). The CC-legacy ``gpt-5-search-api``
    matches the ``gpt-5-search`` deny entry -> False (spec Sec 9 exclusion). The
    empty-``model_id`` -> False guard is preserved.

    Import is function-local: the capabilities package imports ``model_router``
    (Provider/detect_provider), so a module-level import here would form a cycle.
    """
    if not model_id:
        return False
    from server.engine_rebuild.capabilities import resolve

    return resolve(
        model_id, {"provider": provider.value, "model": model_id}
    ).search_via_responses_api


# ---------------------------------------------------------------------------
# Task-based routing
# ---------------------------------------------------------------------------

_TASK_DEFAULTS: dict[str, str] = {
    "main_turn": "claude-sonnet-4-6",
    "compaction": "claude-haiku-4-5",
    "memory_distillation": "claude-haiku-4-5",
    "summary": "claude-haiku-4-5",
}
_FALLBACK_MODEL: str = "claude-sonnet-4-6"


def route_request(task_type: str, preferred_model: str | None = None) -> ModelConfig:
    """Select a model for *task_type*.  *preferred_model* overrides defaults."""
    if preferred_model:
        return get_model_config(preferred_model)
    return get_model_config(_TASK_DEFAULTS.get(task_type, _FALLBACK_MODEL))
