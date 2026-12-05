"""Capability schema -- the canonical vocabulary every consumer speaks.

Spec: docs/superpowers/specs/2026-07-01-epic-b-capability-spine-design.md Sec 5.
The axis-class marking lives HERE (schema), not in merge code: adding an axis
forces the security classification at declaration time (Helper-binding axis-split).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum


class AxisClass(str, Enum):
    # user declaration may set/override freely (worst case: honest API failure)
    WIDENABLE = "widenable"
    # offer requires positive L2/L3 evidence; user may NARROW only; floor hard-caps
    AUTHORITATIVE = "authoritative"


class Layer(str, Enum):
    USER = "user"
    LIVE = "live"
    MANIFEST = "manifest"
    # newmodels: a model with no row of its own takes the row it continues
    # (capabilities/family.py, ``assumed_key``) -- below MANIFEST.
    ASSUMED = "assumed"
    # newmodels: a fact about the provider's API for every chat model it
    # serves there (capabilities/route_facts.json) -- below ASSUMED.
    ROUTE = "route"
    # newmodels: the provider refused a setting an ASSUMED or ROUTE axis put
    # on the wire (capabilities/learned.py). Deny-only; outranks ASSUMED and
    # ROUTE, never MANIFEST, LIVE or USER.
    LEARNED = "learned"
    FLOOR = "floor"
    UNVERIFIED = "unverified"       # manual model-id entry, discovery unreachable
    # A user declared an [A] axis TRUE but the offer formula denied it. DISTINCT
    # from FLOOR (denied-by-absence / cache-miss) so the UI can render
    # "declared by you -- overridden by provider authority" for exactly this
    # state and "capabilities unavailable" for floor (Helper family-verify fold
    # 2026-07-01 -- without this, the two states are indistinguishable).
    USER_OVERRULED = "user_overruled"


# The single registration point. A new axis MUST be added here (classification
# is mandatory) or profile construction fails the completeness tripwire.
AXIS_CLASSES: dict[str, AxisClass] = {
    "context_window": AxisClass.WIDENABLE,
    "max_output_tokens": AxisClass.WIDENABLE,
    "thinking_supported": AxisClass.WIDENABLE,
    "thinking_adaptive": AxisClass.WIDENABLE,
    "thinking_levels": AxisClass.WIDENABLE,
    "thinking_level_default": AxisClass.WIDENABLE,
    "thinking_budget_control": AxisClass.WIDENABLE,
    # Whether the model writes PROGRESS-UPDATE thinking blocks between tool
    # calls (Anthropic: readable only under thinking.display="updates"). The
    # bridge reads it to ask for that display value; manifest-declared per
    # model from the provider's list, never inferred from an id prefix.
    "thinking_progress_updates": AxisClass.WIDENABLE,
    # Whether the provider checks a replayed thinking block against everything
    # sent before it (Anthropic "preserved thinking": an edited prefix is a 400
    # unless the request opts into drop_block). Declared on every Anthropic row
    # from the provider's list, never inferred from an id prefix.
    "thinking_block_binding": AxisClass.WIDENABLE,
    "effort_supported": AxisClass.WIDENABLE,
    "effort_tiers": AxisClass.WIDENABLE,
    # reasonday-d1: the level a model runs at when nothing is asked -- one of
    # its effort_tiers ("" = unstated: the engine's documented fallback).
    "effort_default": AxisClass.WIDENABLE,
    # reasonday-d1: Anthropic's interleaved-thinking beta header does nothing
    # for this model (it interleaves adaptively on its own, or cannot
    # interleave at all). Declared per row from the provider's page; the floor
    # (False) sends the header with manual thinking, as the engine always has.
    "interleaved_beta_unneeded": AxisClass.WIDENABLE,
    "vision": AxisClass.WIDENABLE,
    "pdf_input": AxisClass.WIDENABLE,
    "tool_calling": AxisClass.WIDENABLE,
    "structured_outputs": AxisClass.WIDENABLE,
    "temperature_supported": AxisClass.WIDENABLE,
    "temperature_max": AxisClass.WIDENABLE,
    # Minimum prefix size (tokens) the provider will cache. Below it a
    # cache_control marker is accepted and SILENTLY IGNORED -- no error, no
    # redness, just a burned breakpoint slot -- so the value must come from
    # model config and never from a constant. WIDENABLE like every other
    # numeric: the merge order (USER -> LIVE -> MANIFEST -> FLOOR, first
    # defined wins) puts the CONSERVATIVE 1024 in the floor and the documented
    # per-model 512 in the manifest. No provider API exposes this number, so
    # LIVE never supplies it and the manifest is the only source of a 512.
    "cache_min_tokens": AxisClass.WIDENABLE,
    # geminicache: how many tokens a request must ADD to the previous one for
    # the provider to cache that whole previous request (Gemini 4: 2,050, from
    # https://aistudio.google.com/docs/caching); below it only the earlier
    # part is read and the last N tokens are paid again. 0 = no such rule.
    # The loop's cache watch reads it to judge a zero read fairly.
    "cache_prefix_growth_min_tokens": AxisClass.WIDENABLE,
    # Where Google Cloud (Vertex) serves the model ("global"; "" = no row,
    # today's project-less URL). Read from Google's page per model. The URL
    # builder (vertex_url) reads it from the record-less view only, so a
    # saved override never moves a request (argonglobal).
    "vertex_location": AxisClass.WIDENABLE,
    # vertexpriority P1: Google lists the model for its Priority lane
    # (docs.cloud.google.com/vertex-ai/generative-ai/docs/priority-paygo).
    # The bridge (vertex_priority) takes it from the model's OWN row only, in
    # the record-less view, so a model no page lists never asks for it.
    "vertex_priority": AxisClass.WIDENABLE,
    # vertexpriority P7: the multi-regions besides global that serve the
    # model ("us", "eu"; Google's locations page). The region setting moves
    # a global call only to one of these, read from the model's own row.
    "vertex_regions": AxisClass.WIDENABLE,
    "native_search": AxisClass.AUTHORITATIVE,
    "search_via_responses_api": AxisClass.AUTHORITATIVE,
    "search_max_uses_supported": AxisClass.AUTHORITATIVE,
}


@dataclass(frozen=True)
class CapabilityProfile:
    """Resolved capability record. provenance maps axis name -> Layer that
    decided it (drives the honest UI states -- spec Sec 6 catch C)."""
    model_id: str
    routing_provider: str          # e.g. "vertex" -- what the wire uses
    capability_family: str         # e.g. "google" -- what capabilities key on
    display_name: str = ""
    knowledge_cutoff: str = ""
    context_window: int = 128_000
    max_output_tokens: int = 4_096
    thinking_supported: bool = False
    thinking_adaptive: bool = False
    thinking_levels: tuple[str, ...] = ()
    thinking_level_default: str = ""
    thinking_budget_control: bool = False
    thinking_progress_updates: bool = False
    thinking_block_binding: bool = False
    effort_supported: bool = False
    effort_tiers: tuple[str, ...] = ()
    effort_default: str = ""
    interleaved_beta_unneeded: bool = False
    vision: bool = False
    pdf_input: bool = False
    tool_calling: bool = False
    structured_outputs: bool = False
    temperature_supported: bool = True
    temperature_max: float | None = 2.0
    cache_min_tokens: int = 1_024
    cache_prefix_growth_min_tokens: int = 0
    vertex_location: str = ""
    vertex_priority: bool = False
    vertex_regions: tuple[str, ...] = ()
    native_search: bool = False
    search_via_responses_api: bool = False
    search_max_uses_supported: bool = False
    provenance: dict[str, Layer] = field(default_factory=dict)
