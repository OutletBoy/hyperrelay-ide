"""The two merge operators (spec Sec 6). NEVER conflated:
- WIDENABLE axes: first-defined wins, per axis, in the order
  USER -> LIVE -> MANIFEST -> ASSUMED -> ROUTE -> FLOOR.
- AUTHORITATIVE boolean offer:
    offer = (L2 evidence OR L3 'offer') AND NOT L3 'deny'
            AND handler-gate AND NOT L1 deny
  When neither LIVE evidence nor the model's own row says a word, the
  ASSUMED row's word decides, else the ROUTE's (newmodels). L1 can never
  CREATE an offer; floor never offers; absence = deny.
- LEARNED (newmodels) is deny-only: it narrows an axis ONLY where ASSUMED or
  ROUTE decided it -- a boolean goes False, the output limit goes down to the
  number the provider named, the Gemini level list goes empty. A learned "limit unknown" (None) returns the
  limit to the floor, provenance FLOOR, so the wire treats it as unknown
  (model_router: ``max_output_known``). It never touches what USER, LIVE or
  MANIFEST decided: a row or a listing that appears later clears it.
- AUTHORITATIVE numerics (none in v1): min across defined layers.
Provenance records the deciding layer per axis.
"""
from __future__ import annotations

from typing import Any

from server.engine_rebuild.capabilities.profile import (
    AXIS_CLASSES, AxisClass, Layer,
)

_SEARCH_AXES = ("native_search", "search_via_responses_api",
                "search_max_uses_supported")
_INFERRED = (Layer.ASSUMED, Layer.ROUTE)


def _learned_value(axis: str, decided: Any, learned: dict[str, Any],
                   floor: dict[str, Any]) -> tuple[Any, Layer] | None:
    """What a learned denial makes of an inferred *decided* value, or None
    when nothing was learned for *axis* (or it would not narrow)."""
    if axis not in learned:
        return None
    value = learned[axis]
    if value is None:                       # the limit is not known after all
        return floor.get(axis), Layer.FLOOR
    if isinstance(value, tuple):            # a list axis denied whole (no levels)
        return ((), Layer.LEARNED) if decided else None
    if isinstance(value, bool) or isinstance(decided, bool):
        return (False, Layer.LEARNED) if decided is not False else None
    if isinstance(value, int) and isinstance(decided, int) and value < decided:
        return value, Layer.LEARNED
    return None


def merge_axes(
    *,
    user: dict[str, Any],
    live: dict[str, Any],
    manifest: dict[str, Any],
    floor: dict[str, Any],
    handler_search_allowed: bool,
    assumed: dict[str, Any] | None = None,
    route: dict[str, Any] | None = None,
    learned: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], dict[str, Layer]]:
    assumed = assumed or {}
    route = route or {}
    learned = learned or {}
    merged: dict[str, Any] = {}
    prov: dict[str, Layer] = {}

    axis_names = set(AXIS_CLASSES) & (
        set(user) | set(live) | set(manifest) | set(assumed) | set(route)
        | set(floor)
    )
    for axis in sorted(axis_names):
        klass = AXIS_CLASSES[axis]
        if klass is AxisClass.WIDENABLE:
            for layer_enum, layer_dict in (
                (Layer.USER, user), (Layer.LIVE, live),
                (Layer.MANIFEST, manifest), (Layer.ASSUMED, assumed),
                (Layer.ROUTE, route), (Layer.FLOOR, floor),
            ):
                if axis in layer_dict and layer_dict[axis] is not None:
                    merged[axis] = layer_dict[axis]
                    prov[axis] = layer_enum
                    break
            if prov.get(axis) in _INFERRED:
                narrowed = _learned_value(axis, merged[axis], learned, floor)
                if narrowed is not None:
                    merged[axis], prov[axis] = narrowed
            continue

        # AUTHORITATIVE boolean offer (all v1 [A] axes are boolean)
        manifest_value = manifest.get(axis)          # 'offer' | 'deny' | None
        live_evidence = live.get(axis) is True
        inferred_layer = None
        if not live_evidence and manifest_value not in ("offer", "deny"):
            for layer_enum, layer_dict in ((Layer.ASSUMED, assumed),
                                           (Layer.ROUTE, route)):
                if layer_dict.get(axis) in ("offer", "deny"):
                    manifest_value, inferred_layer = layer_dict[axis], layer_enum
                    break
        manifest_offer = manifest_value == "offer"
        manifest_deny = manifest_value == "deny"
        learned_deny = (inferred_layer is not None and manifest_offer
                        and learned.get(axis) is False)
        user_deny = user.get(axis) is False
        gate = handler_search_allowed if axis in _SEARCH_AXES else True

        offer = (live_evidence or manifest_offer) and not manifest_deny \
            and gate and not user_deny and not learned_deny

        merged[axis] = offer
        stated = inferred_layer or Layer.MANIFEST
        if user_deny and (live_evidence or manifest_offer):
            prov[axis] = Layer.USER            # user's narrow decided it
        elif learned_deny:
            prov[axis] = Layer.LEARNED         # the provider refused it
        elif manifest_deny:
            prov[axis] = stated
        elif offer and live_evidence:
            prov[axis] = Layer.LIVE
        elif offer and manifest_offer:
            prov[axis] = stated
        elif user.get(axis) is True:
            # user tried to WIDEN and was refused (no evidence / gate) --
            # DISTINCT from plain absence so the UI can say "declared by you,
            # overridden by provider authority" (never a dead toggle).
            prov[axis] = Layer.USER_OVERRULED
        else:
            prov[axis] = Layer.FLOOR           # denied-by-absence/gate
    return merged, prov
