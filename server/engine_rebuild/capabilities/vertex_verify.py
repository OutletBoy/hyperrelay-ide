"""Epic B Slice B5-ii-d -- Vertex candidate assembly + parallel countTokens
verification.

A Vertex API key cannot ENUMERATE the Google publisher catalog (probe-settled:
all 8 enumeration shapes fail -- 403 AI-Studio-blocked / 404 path / 401
OAuth-only). But Google's zero-cost ``:countTokens`` endpoint DISCRIMINATES a
real model from a bogus/retired one cleanly (real -> 200, bogus/retired -> 404)
for FREE (the Vertex CountTokens doc, re-verified 2026-07-12: "There is no
charge or quota restriction for using the CountTokens API"; ceiling 3000
req/min >> our ~40/action).

So instead of asking the user to TYPE model ids (R12: typing is never a default
path), the server ASSEMBLES a candidate set and VERIFIES each candidate against
the user's key. The add-flow renders verified models normally and unverified
ones DIMMED (never hidden -- a transient 404 must not disappear a model; the
spec Sec-15 absence-is-signal principle).

Candidate assembly (deduped, capped -- three sources):
  1. MANIFEST seeds -- ``known_models("vertex")`` (the ii-c catalog). Seeds are
     included FIRST and are NEVER truncated by the cap.
  2. GENERATED GRID (R13) -- version x variant x suffix arrays -> a family-shaped
     id set (``gemini-<v>-<var><suf>``). A DAY-ONE release following the family
     naming surfaces as VERIFIED without anyone typing; extending the grid =
     editing the module-level arrays below, nothing else.
  3. LIVE AI-STUDIO cross-feed (R14) -- added in the sibling commit; joins the
     candidate set WHEN a Google AI-Studio key is available server-side.

Key hygiene (spec Sec 9.3): the api_key transits ONLY as the x-goog-api-key
header inside ``adapters.google.count_tokens_probe`` (the pinned-host single
source). It is NEVER logged, echoed, or interpolated into any string in this
module.
"""
from __future__ import annotations

import asyncio
from typing import Any

from server.engine_rebuild.agent_capabilities import known_models
from server.engine_rebuild.capabilities.adapters import google
from server.engine_rebuild.capabilities import gemini_roster
from server.engine_rebuild.capabilities.shared_tls import shared_tls


# --------------------------------------------------------------------------
# The generated candidate grid (R13). EXTENDING THE GRID = editing these three
# arrays, nothing else -- a new Gemini family/version surfaces as verified
# without anyone typing. The tokens are deliberately data, not code.
# --------------------------------------------------------------------------
_GRID_VERSIONS: tuple[str, ...] = ("1.5", "2.0", "2.5", "3", "3.1", "3.5", "4")
_GRID_VARIANTS: tuple[str, ...] = ("flash", "pro", "flash-lite")
_GRID_SUFFIXES: tuple[str, ...] = ("", "-preview")

# Candidate ceiling. ~40 parallel countTokens probes is FAR under the 3000/min
# free ceiling. Manifest seeds are exempt from truncation (see _assemble).
_CANDIDATE_CAP = 40


def grid_candidates() -> list[str]:
    """The generated version/variant/suffix grid -> ``gemini-<v>-<var><suf>`` ids.

    Public (not underscored) so the tests can assert the grid shape directly
    against the R13 arrays (the oracle is the STATED grid rule, never the code).
    """
    out: list[str] = []
    for version in _GRID_VERSIONS:
        for variant in _GRID_VARIANTS:
            for suffix in _GRID_SUFFIXES:
                out.append(f"gemini-{version}-{variant}{suffix}")
    return out


def _assemble(
    seeds: list[dict],
    grid: list[str],
    live: list[tuple[str, str]],
) -> tuple[list[str], dict[str, str], list[str], bool]:
    """Merge the three candidate sources into a deduped, capped id list.

    Order: manifest seeds FIRST (never truncated), then grid, then live fillers.
    The cap bounds the TOTAL; seeds beyond the cap are still all kept (a seed is
    a curated known model -- dropping it would hide a real model), so
    ``truncated`` reports only that FILLER candidates (grid/live) were dropped.

    Returns ``(candidate_ids, name_map, sources, truncated)`` where ``name_map``
    resolves a display name (seed catalog name wins; else the live AI-Studio
    name; else "") and ``sources`` lists only the sources that CONTRIBUTED.
    """
    name_map: dict[str, str] = {}
    seed_ids: list[str] = []
    seen: set[str] = set()

    for entry in seeds:
        mid = (entry.get("model_id") or "").strip()
        if not mid or mid in seen:
            continue
        seen.add(mid)
        seed_ids.append(mid)
        name_map[mid] = entry.get("display_name") or ""

    fillers: list[str] = []
    live_by_id = {mid: name for mid, name in live if mid}
    for mid in grid + list(live_by_id):
        mid = (mid or "").strip()
        if not mid or mid in seen:
            continue
        seen.add(mid)
        fillers.append(mid)
        # seed catalog name already won above; a live name fills a gap only.
        if mid not in name_map or not name_map[mid]:
            name_map[mid] = live_by_id.get(mid, "")

    room = _CANDIDATE_CAP - len(seed_ids)
    if room <= 0:
        kept_fillers: list[str] = []
        truncated = bool(fillers)
    else:
        kept_fillers = fillers[:room]
        truncated = len(fillers) > room

    candidate_ids = seed_ids + kept_fillers

    sources: list[str] = []
    if seed_ids:
        sources.append("manifest")
    # grid always generates candidates; report it when any grid id survived.
    if any(mid in candidate_ids for mid in grid):
        sources.append("grid")
    if live_by_id and any(mid in candidate_ids for mid in live_by_id):
        sources.append("live_ai_studio")

    return candidate_ids, name_map, sources, truncated


async def verify_models(
    api_key: str,
    provider: str,
    *,
    relay_dir: str | None = None,
    agent_manager: Any = None,
    project: str = "",
) -> dict:
    """Assemble the Vertex candidate set and countTokens-verify each against
    *api_key*. ``project`` is the Google Cloud project paired with that key
    (the agent record's, or the request's); a model the manifest locates is
    verified only with one, and comes back unverified without (argonglobal).

    Returns the verify-models payload::

        {"provider": "vertex",
         "models": [{"model_id", "display_name", "verified": bool}, ...],
         "candidate_sources": ["manifest", "grid", ...],
         "truncated": bool}

    ``provider`` is accepted for symmetry with the route contract (vertex-class
    only); the route rejects a non-vertex provider before calling this. Seeds
    come from ``known_models("vertex")`` (the ii-c catalog, google family);
    verification fans out over ``count_tokens_probe`` (advisory, never raises),
    so one slow/errored probe never aborts the set.
    """
    seeds = known_models("vertex", relay_dir=relay_dir)
    grid = grid_candidates()
    live = await _live_candidates(agent_manager)

    candidate_ids, name_map, sources, truncated = _assemble(seeds, grid, live)

    # ONE shared client for the whole fan-out (LA live-verify defect, measured
    # 2026-07-12): per-probe clients meant 40 concurrent TLS handshakes to the
    # same host -- contention pushed ~11s probes into the 30s timeout (35s
    # server-side / ~45s at the UI, past the "~30s" promise). Shared client =
    # the fan-out costs one probe's latency (~11.5s worst tail, measured).
    # google.httpx (not a direct import) keeps the module's single httpx seam.
    # The project rides only when there is one, so a probe seam that predates
    # it keeps working (argonglobal).
    paired = {"project": project} if project else {}
    async with google.httpx.AsyncClient(verify=shared_tls(), timeout=google._TIMEOUT) as shared:
        verified_flags = await asyncio.gather(
            *(google.count_tokens_probe(mid, api_key, client=shared, **paired)
              for mid in candidate_ids)
        )

    models = [
        {"model_id": mid,
         "display_name": name_map.get(mid, ""),
         "verified": bool(ok)}
        for mid, ok in zip(candidate_ids, verified_flags)
    ]
    # verified first, then each group by model_id.
    models.sort(key=lambda m: (not m["verified"], m["model_id"]))

    return {
        "provider": "vertex",
        "models": models,
        "candidate_sources": sources,
        "truncated": truncated,
    }


# The AI-Studio-kind key iterator (R14) lives in gemini_roster (vertexroster):
# the Detect merger and this cross-feed read ONE kind split, so it cannot
# drift. Same contract: every DISTINCT raw rostered AI-Studio-kind key, roster
# order, Vertex-kind records excluded, never raises. gemini_roster does not
# import this module (no cycle).
_iter_ai_studio_keys = gemini_roster.iter_ai_studio_keys


async def _live_candidates(agent_manager: Any = None) -> list[tuple[str, str]]:
    """The AI-Studio cross-feed source (R14): the LIVE AI-Studio enumeration of a
    rostered Google key, joined into the Vertex candidate set.

    Tries EACH candidate key until one enumerates (first-key-wins was the
    2026-07-12 cross-feed miss: the first roster match carried a key that 403s
    on AI-Studio, silently dropping the source while a working AIza key sat
    further down the roster). Non-fatal by construction (spec Sec-15 rule 2 --
    absence never subtracts): no manager, no candidate key, or every
    enumeration failing all degrade to ``[]`` (the source simply drops from
    candidate_sources; the manifest+grid candidates are unaffected). Returns
    ``[(model_id, display_name), ...]``.
    """
    if agent_manager is None:
        return []
    for key in _iter_ai_studio_keys(agent_manager):
        try:
            models = await google.discover_ai_studio(key)
        except Exception:
            continue  # this key can't enumerate (e.g. Vertex-class) -- try the next
        out = [(m.model_id, m.display_name) for m in models if m.model_id]
        if out:
            return out
    return []
