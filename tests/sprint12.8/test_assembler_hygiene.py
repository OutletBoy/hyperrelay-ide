"""Assembler hygiene tests (web-search query/date hygiene effort).

Task B: the date/time orientation block reports the user's LOCAL PC time, not UTC.
(Task A's web_search_hygiene cached-segment tripwire is appended by the
sec.4.5.9 worker -- see the plan's Task A.)
"""
from datetime import datetime, timezone, timedelta
from unittest.mock import patch, MagicMock

from server.engine_rebuild.assembler import _build_date_orientation_block


def test_date_block_reports_local_not_utc(monkeypatch):
    # toolsfirst S1: the date left the system prompt (it broke the prompt
    # cache every minute). The block is now static; each saved message carries
    # its own clock note, rendered in the person's LOCAL zone -- that is where
    # "local, not UTC" is pinned now.
    from server.engine_rebuild import model_notes
    est = timezone(timedelta(hours=-5), "EST")
    monkeypatch.setattr(model_notes, "_to_local", lambda dt: dt.astimezone(est))
    note = model_notes.clock_note("2026-06-06T19:30:00+00:00")
    assert "June 06, 2026" in note     # date present; weekday NOT asserted
    assert "14:30" in note             # 19:30 UTC is 14:30 in the local zone
    assert "UTC" not in note           # the bug once fixed here: no hard-coded UTC
    assert "EST" in note               # %Z renders the local zone label
    block = _build_date_orientation_block()
    assert "2026" not in block and "14:30" not in block   # no clock in system
    assert "factual current events" in block  # temporal clause unchanged


# ===========================================================================
# Task A: web_search_hygiene cached-static segment tripwire (sec.4.5.9 worker)
# ===========================================================================
# Structural tripwire only -- asserts the segment is PRESENT in the assembled
# prompt and rides the cached static section. It does NOT assert the nudge's
# prose, which is the context-isolated worker's product (ADR-031 BCG).
#
# _make_minimal_config and _patched_assemble are copied VERBATIM from
# tests/test_b5_cache_policy_pair.py. The new produce_web_search_hygiene_block
# is NOT in _patched_assemble's patch list, so it runs unmocked and its
# static_pair + fingerprint appear in the payload.


def _make_minimal_config(**overrides):
    """Build a PromptCompilationConfig with safe defaults for testing."""
    from server.engine_rebuild.assembler import PromptCompilationConfig
    defaults = dict(
        agent_name="test-agent",
        agent_id="agent-001",
        provider="anthropic",
        model="claude-sonnet-4-6",
        project_root="/tmp/project",
        relay_dir="/tmp/relay",
        enabled_tools=(),
        session_context={},
    )
    defaults.update(overrides)
    return PromptCompilationConfig(**defaults)


def _patched_assemble(config, *, force_static_text: str):
    """
    Run assemble() with all heavy dependencies mocked.

    ``force_static_text`` is returned by every static producer so we can
    control the total static character count precisely.
    """
    from server.engine_rebuild.assembler import assemble

    static_block = force_static_text

    with (
        patch("server.engine_rebuild.assembler.get_identity_prefix",
              return_value="PREFIX:"),
        patch("server.engine_rebuild.assembler.detect_session_kind",
              return_value=MagicMock()),
        patch("server.engine_rebuild.assembler.produce_intro_block",
              return_value=static_block),
        patch("server.engine_rebuild.assembler.produce_system_rules_block",
              return_value=""),
        patch("server.engine_rebuild.assembler.produce_task_guidance_block",
              return_value=""),
        patch("server.engine_rebuild.assembler.produce_action_safety_block",
              return_value=""),
        patch("server.engine_rebuild.assembler.produce_tool_priority_block",
              return_value=""),
        patch("server.engine_rebuild.assembler.produce_communication_style_block",
              return_value=""),
        patch("server.engine_rebuild.assembler.produce_response_efficiency_block",
              return_value=""),
        patch("server.engine_rebuild.assembler.gather_environment",
              side_effect=RuntimeError("no filesystem in test")),
        patch("server.engine_rebuild.assembler.evaluate_registry",
              return_value=[]),
        patch("server.engine_rebuild.assembler.get_default_registry",
              return_value=[]),
        patch("server.engine_rebuild.assembler.build_context_from_config",
              return_value=MagicMock()),
    ):
        return assemble(config)


def test_web_search_hygiene_segment_present_and_cached():
    config = _make_minimal_config()
    # Force a large static block so the cache-partition boundary IS emitted
    # (=> a cached pre-boundary section exists).
    payload = _patched_assemble(config, force_static_text="z" * 8000)
    # C1: the single boundary_index became a tuple of breakpoint indices, and
    # the gate became a per-model TOKEN floor rather than a 1024-CHAR one --
    # hence the larger forced block, which must clear ~512 tokens rather than
    # 1024 characters. A non-empty tuple is the same fact the old
    # `boundary_index >= 0` asserted: a cached prefix exists.
    assert payload.cache_breakpoints
    names = [fp.section_name for fp in payload.diagnostics.section_fingerprints]
    # The nudge is a CACHED static_pair (static_pairs sit pre-boundary by construction).
    assert "web_search_hygiene" in names
