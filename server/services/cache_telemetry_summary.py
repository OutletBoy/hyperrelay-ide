"""
Cache-Telemetry Summary -- the READ side of the C2 prompt-cache record
=====================================================================
Aggregates ``CacheTelemetryRecord`` values into the payload the cost dashboard
renders.  C3 scope: this is the reader the 2026-07-07 audit found MISSING.

The dashboard was writer-less -- it read a ``cost_telemetry.jsonl`` that nothing
produced, so it rendered an empty page indefinitely, and an empty page is
indistinguishable from "caching is not working".  C2 landed the record; this
module is what finally connects the two.

SCOPE, HELD NARROW ON PURPOSE
-----------------------------
Every number below is derived from a field the record already carries.  No new
metric is invented here.  A dashboard that shows a number its underlying record
cannot justify is how a measurement surface starts lying, and this whole chain
exists to be measured rather than assumed.

The switch-rate split is the one thing that LOOKS like a new metric and is not:
both ``followed_agent_switch`` and ``followed_mode_switch`` are record fields,
and spec acceptance (i) requires the hit ratio be readable split by them.  It has
to be, because both are ordinary one-click user actions that STRUCTURALLY
invalidate the cache -- an agent switch re-renders the whole history under the
Team Protocol, and a mode switch changes the tool array, which invalidates tools,
system and messages together.  Averaged in with steady-state turns they drag the
ratio down and invite someone to "fix" a system that is behaving correctly.

WHY THIS IS NOT IN ``cache_telemetry``
--------------------------------------
That module is the engine-side recorder: it owns the record shape, the switch
detection and the floor self-check.  Presentation shape is a different concern
with a different consumer (an HTTP route), and folding it in would make the
engine module import-heavier for every turn in order to serve a page almost no
turn looks at.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from typing import Any

from server.engine_rebuild.cache_telemetry import (
    CacheTelemetryRecord,
    clean_lane,
    recent_cache_records,
)


def _count_lane(bucket: dict[str, Any], lane: str) -> None:
    if not lane:
        return
    lanes = bucket.setdefault("lanes", {})
    lanes[lane] = lanes.get(lane, 0) + 1


def _empty_bucket() -> dict[str, Any]:
    return {
        "record_count": 0,
        "cache_read_tokens": 0,
        "cache_written_tokens": 0,
        "uncached_input_tokens": 0,
        "hit_ratio": 0.0,
    }


def _accumulate(bucket: dict[str, Any], record: CacheTelemetryRecord) -> None:
    bucket["record_count"] += 1
    bucket["cache_read_tokens"] += record.cache_read_tokens
    bucket["cache_written_tokens"] += record.cache_written_tokens
    bucket["uncached_input_tokens"] += record.uncached_input_tokens


def _finalize_hit_ratio(bucket: dict[str, Any]) -> None:
    """reads / (reads + writes + uncached).

    Every input token lands in exactly one of the three buckets, so the
    denominator is the total input actually accounted for -- not a separately
    reported total that could disagree with the parts.  A zero denominator
    yields 0.0 rather than an error: "no traffic yet" is a legitimate state the
    dashboard must render.
    """
    denominator = (
        bucket["cache_read_tokens"]
        + bucket["cache_written_tokens"]
        + bucket["uncached_input_tokens"]
    )
    if denominator <= 0:
        bucket["hit_ratio"] = 0.0
        return
    bucket["hit_ratio"] = bucket["cache_read_tokens"] / denominator


def summarize_cache_records(
    records: Sequence[CacheTelemetryRecord] | Iterable[CacheTelemetryRecord] | None = None,
) -> dict[str, Any]:
    """Aggregate cache telemetry into the dashboard payload.

    Called with no argument, reads the engine's live retained record buffer --
    which is the connection that makes this a dashboard rather than a function.
    An explicit sequence may be passed for testing or for a filtered view.

    Returns totals, a per-provider breakdown (carrying each provider's
    ``source_fields`` so the Sec 14 mapping stays auditable from the read side),
    the steady-state / followed-a-switch split required by spec acceptance (i),
    and the P-2 floor-suspect verdicts -- surfaced, never silent.
    """
    if records is None:
        records = recent_cache_records()
    records = tuple(records)

    totals = _empty_bucket()
    by_provider: dict[str, dict[str, Any]] = {}
    by_switch = {
        "steady_state": _empty_bucket(),
        "followed_switch": _empty_bucket(),
    }
    floor_suspect_models: list[str] = []

    for record in records:
        _accumulate(totals, record)

        provider_bucket = by_provider.setdefault(record.provider, _empty_bucket())
        # Seeded lazily so a provider only ever advertises the fields its own
        # bridge actually mapped -- an empty list here would read as "this
        # provider reports nothing", which is a claim, not an absence.
        provider_bucket.setdefault("source_fields", [])
        for field in record.source_fields:
            if field not in provider_bucket["source_fields"]:
                provider_bucket["source_fields"].append(field)
        _accumulate(provider_bucket, record)

        lane = clean_lane(getattr(record, "lane", ""))
        _count_lane(provider_bucket, lane)

        by_model = provider_bucket.setdefault("by_model", {})
        model_bucket = by_model.setdefault(record.model, _empty_bucket())
        _accumulate(model_bucket, record)
        _count_lane(model_bucket, lane)

        followed = record.followed_agent_switch or record.followed_mode_switch
        _accumulate(by_switch["followed_switch" if followed else "steady_state"], record)

        if record.floor_suspect and record.model not in floor_suspect_models:
            floor_suspect_models.append(record.model)

    _finalize_hit_ratio(totals)
    for bucket in by_provider.values():
        _finalize_hit_ratio(bucket)
        for model_bucket in bucket.get("by_model", {}).values():
            _finalize_hit_ratio(model_bucket)
    for bucket in by_switch.values():
        _finalize_hit_ratio(bucket)

    return {
        "record_count": len(records),
        "totals": totals,
        "by_provider": by_provider,
        "by_switch": by_switch,
        "floor_suspect_count": sum(1 for r in records if r.floor_suspect),
        "floor_suspect_models": floor_suspect_models,
    }
