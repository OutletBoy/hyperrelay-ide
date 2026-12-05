"""Compaction slice C-10 (MM1 + the no-telemetry entries): the per-model cache
floors in the capability manifest equal the vendor's own published list, and
every provider class the engine can route to has an explicit row in the
cache-telemetry map.

Vendor sources, re-read for this slice on 2026-09-25 (docs pages, no key, no
provider API call -- D43):

* Anthropic, "Prompt caching", section "Cache limitations":
  https://platform.claude.com/docs/en/build-with-claude/prompt-caching
  "the minimum cacheable prompt length is:
     512 tokens for Claude Fable 5.1, Claude Mythos 5.1, Claude Opus 5.5,
       Claude Opus 5, Claude Fable 5, and Claude Mythos 5
     2,048 tokens for Claude Mythos Preview and Claude Opus 4.7
     4,096 tokens for Claude Opus 4.6 and Claude Opus 4.5
     1,024 tokens for Claude Opus 4.8, Claude Sonnet 5, Claude Sonnet 4.6,
       Claude Sonnet 4.5, Claude Opus 4.1, Claude Opus 4, and Claude Sonnet 4
     4,096 tokens for Claude Haiku 4.5
     2,048 tokens for Claude Haiku 3.5"
  "Any requests to cache fewer than this number of tokens will be processed
  without caching, and no error is returned."
* Anthropic, the claude-api skill's shared/prompt-caching.md:133-135 (bundled
  2.1.322, re-read 2026-11-19 for nightred19-b), its minimum table row:
  "| Claude Opus 5.5, Claude Opus 5, Claude Fable 5, Claude Mythos 5, Claude
   Fable 5.1, Claude Mythos 5.1, Claude Fable 5.2, Claude Mythos 5.2, Claude
   Sonnet 5.5 and Claude Haiku 5.5 (...) | 512 tokens |" -- the source of the
  Fable 5.2 and Sonnet 5.5 rows (Sonnet 5.5's manifest floor was 1024, a guess
  above the vendor value; set to 512 the same change).
* Google, "Context caching" (Gemini API), minimum input token table:
  https://ai.google.dev/gemini-api/docs/caching
  Gemini 3.5-3.8 Flash and 3.1 Pro Preview 4,096; Gemini 2.5 Flash and
  2.5 Pro 2,048. No cache marker is ever sent to Google, so these floors feed
  estimates and savings claims only.

The three Mythos models are "limited availability" on the vendor's models
page and have no published API id, so the manifest cannot key a row for them
without inventing one (CLAUDE.md sec-25). They keep the logged fall-through,
and the unlisted-id test below uses one of them to prove the log still fires.
"""

from __future__ import annotations

import importlib
import logging
from pathlib import Path

import pytest

from server.engine_rebuild import cache_policy
from server.engine_rebuild.capabilities.manifest import load_manifest, match_manifest

# id -> documented floor. One row per model the vendor lists AND the manifest
# can resolve to a row of its own.
ANTHROPIC_FLOORS: dict[str, int] = {
    "claude-fable-5-2": 512,     # prompt-caching.md:135 (skill copy, see above)
    "claude-sonnet-5-5": 512,    # prompt-caching.md:135 (skill copy, see above)
    "claude-fable-5-1": 512,
    "claude-opus-5-5": 512,
    "claude-opus-5": 512,
    "claude-fable-5": 512,
    "claude-opus-4-7": 2_048,
    "claude-opus-4-6": 4_096,
    "claude-opus-4-5": 4_096,
    "claude-haiku-4-5": 4_096,
    "claude-opus-4-8": 1_024,
    "claude-sonnet-5": 1_024,
    "claude-sonnet-4-6": 1_024,
    "claude-sonnet-4-5": 1_024,
    "claude-opus-4": 1_024,
    "claude-sonnet-4": 1_024,
    "claude-haiku-3-5": 2_048,
}
# The two Google ids the compaction spec names. Gemini 2.5 Flash (2,048) and
# 3.1 Pro Preview (4,096) are on the same vendor table but are NOT given a
# floor here: R14 (LA-ratified 2026-07-11) pins 2.5 Flash-Lite and 3.1 Pro
# Preview as verbatim axis copies of 2.5 Flash and 3.1 Pro
# (tests/sprint_epic_b/test_r14_gemini_manifest_entries.py), so a floor on
# either side is a capability change that needs its own ratification.
GOOGLE_FLOORS_ESTIMATE_ONLY: dict[str, int] = {
    "gemini-2.5-pro": 2_048,
    "gemini-3.5-flash": 4_096,
    # argonrow: Gemini 4 Argon, implicit caching only, "4,096-token minimum"
    # (Agent Platform Gemini 4 Argon model page, read 2026-10-25,
    # https://docs.cloud.google.com/gemini-enterprise-agent-platform/models/
    # gemini/4-argon); estimates only, like the rows above.
    "gemini-4-argon": 4_096,
    # carbonrow: Gemini 4 Carbon, Hydrogen and Neon, implicit caching only,
    # "4,096-token minimum" (their Agent Platform model pages and
    # aistudio.google.com/docs/caching, read 2026-11-18); estimates only.
    "gemini-4-carbon": 4_096,
    "gemini-4-hydrogen": 4_096,
    "gemini-4-neon": 4_096,
}
VENDOR_FLOORS = {**ANTHROPIC_FLOORS, **GOOGLE_FLOORS_ESTIMATE_ONLY}
# Vendor-listed, but with NO manifest row of its own. modelsense-floor attempt 2
# reads the floor through resolve(), where only a model's own row (or its
# snapshot's parent) counts, so Opus 4.1 no longer borrows the Opus 4 row: it
# gets the conservative 1,024 -- which is also its documented value -- and the
# fall-through is logged, the honest signal that it has no row yet.
DOCUMENTED_BUT_NO_OWN_ROW: dict[str, int] = {
    "claude-opus-4-1": 1_024,
}


def _fall_through_warnings(caplog) -> list[str]:
    return [
        r.getMessage() for r in caplog.records
        if r.name == cache_policy._log.name
        and "no documented cache floor" in r.getMessage()
    ]


@pytest.mark.parametrize("model_id,floor", sorted(VENDOR_FLOORS.items()))
def test_mm1_manifest_floors_match_vendor_list(model_id, floor, caplog):
    """Each listed id resolves to its documented floor FROM THE MANIFEST.

    The provenance arm matters as much as the number: 1,024 is also the
    conservative fall-through, so a Sonnet 4.6 that resolved 1,024 by falling
    through would pass a number-only check while still logging "no documented
    cache floor". The warning must be absent.
    """
    caplog.set_level(logging.WARNING, logger=cache_policy._log.name)
    assert cache_policy.resolve_cache_min_tokens(model_id) == floor
    assert _fall_through_warnings(caplog) == [], model_id


@pytest.mark.parametrize("model_id", sorted(VENDOR_FLOORS))
def test_mm1_floor_is_declared_on_the_row_that_resolves(model_id):
    """The value lives on the row the id matches -- never inherited from a
    looser row by accident (match_manifest takes ONE row and does not merge)."""
    match = match_manifest(load_manifest(), model_id)
    assert match.matched_key, model_id
    assert match.axes.get("cache_min_tokens") == VENDOR_FLOORS[model_id], (
        model_id, match.matched_key,
    )


@pytest.mark.parametrize("model_id", ["claude-mythos-5", "some-model-nobody-knows",
                                      *sorted(DOCUMENTED_BUT_NO_OWN_ROW)])
def test_mm1_unlisted_id_still_logs_its_fall_through(model_id, caplog):
    """Negative polarity: an id with no manifest floor falls to the
    conservative 1,024 AND says so. `claude-mythos-5` is here on purpose: the
    vendor documents 512 for it but publishes no API id, so no row exists and
    the log is the honest signal."""
    caplog.set_level(logging.WARNING, logger=cache_policy._log.name)
    assert cache_policy.resolve_cache_min_tokens(model_id) == 1_024
    assert len(_fall_through_warnings(caplog)) == 1, model_id


def test_mm1_no_manifest_row_carries_an_undocumented_floor():
    """Every row that declares a floor is one the vendor list names. A floor
    on any other row is a guess,
    and a guessed floor that is too low is silently ignored by the provider."""
    manifest = load_manifest()
    documented_rows = {
        match_manifest(manifest, mid).matched_key for mid in VENDOR_FLOORS
    }
    declared = {
        key for key, entry in manifest.entries.items()
        if "cache_min_tokens" in entry.get("axes", {})
    }
    assert declared - documented_rows == set()


# ---------------------------------------------------------------------------
# The no-telemetry entries (Paths table, local row)
# ---------------------------------------------------------------------------

LOCAL_PROVIDERS = ("ollama", "lmstudio", "openai_compat")


@pytest.mark.parametrize("provider", LOCAL_PROVIDERS)
def test_no_telemetry_entries_are_explicit(provider):
    """Each local provider class has its OWN row, marked as a provider that
    documents no cache fields -- the absence is audited, not silent."""
    from server.engine_rebuild import cache_telemetry
    from server.engine_rebuild.model_router import Provider

    assert Provider(provider).value == provider  # the enum spelling the router uses
    row = cache_telemetry.USAGE_MAPPING_POSITIONS.get(provider)
    assert row is not None, provider
    bridge, reader, status = row
    assert status == cache_telemetry.NO_DOCUMENTED_TELEMETRY
    # The row names the code that actually runs: the local classes share the
    # chat-completions bridge, which calls the chat reader on every usage block
    # and reports only a figure a server volunteers (never a fabricated zero).
    assert bridge == "openai_stream"
    bridge_mod = importlib.import_module(f"server.engine_rebuild.{bridge}")
    assert reader is not None and callable(getattr(bridge_mod, reader))


def test_no_telemetry_status_is_only_on_providers_without_documented_fields():
    """Other polarity: no documented cloud provider is marked no-telemetry, and
    the only rows so marked are the local classes."""
    from server.engine_rebuild import cache_telemetry

    marked = {
        p for p, (_b, _r, s) in cache_telemetry.USAGE_MAPPING_POSITIONS.items()
        if s == cache_telemetry.NO_DOCUMENTED_TELEMETRY
    }
    assert marked == set(LOCAL_PROVIDERS)


def test_every_routable_provider_has_a_telemetry_row():
    """Enforcer for the map's key set (ADR-072): every Provider member the
    router can hand a bridge has a row, so a new provider cannot ship without
    deciding its telemetry. The exclusions are DERIVED: the dispatcher's own
    deferred set (no bridge yet) plus `unknown` (unroutable by definition)."""
    from server.engine_rebuild import api_client, cache_telemetry
    from server.engine_rebuild.model_router import Provider

    not_bridged = {p.value for p in api_client._DEFERRED_PROVIDERS} | {"unknown"}
    for member in Provider:
        if member.value in not_bridged:
            continue
        assert member.value in cache_telemetry.USAGE_MAPPING_POSITIONS, member.value


def test_mm3_responses_write_comment_matches_the_vendor_page():
    """MM3: the Responses reader's comment no longer doubts that
    `cache_write_tokens` is documented under `input_tokens_details`."""
    src = Path(importlib.import_module(
        "server.engine_rebuild.cache_usage_mapping").__file__).read_text(encoding="utf-8")
    assert "appears in no doc example" not in src
    assert "usage.input_tokens_details.cache_write_tokens" in src
