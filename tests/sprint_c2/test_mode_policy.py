"""Slice A -- mode_policy matrix authority. Oracle = spec 2026-06-27-c2-mode-system-design.md sec.4."""
import pytest

from server.engine_rebuild.mode_policy import (
    Tier,
    CANONICAL_MODES,
    RELAY_TOOL_NAMES,
    UNGATED_CONTROL_TOOLS,
    normalize_interaction_mode,
    availability_tiers,
    approval_posture,
    tool_tier,
    is_tool_available,
)


def test_tier_enum_members():
    assert {t.name for t in Tier} == {
        "READ", "EDIT", "EXECUTE", "NET_READ", "NET_SEARCH", "NET_FETCH", "NET_EGRESS",
        "IMAGE_GEN",
    }


def test_canonical_modes_are_the_nine():
    assert CANONICAL_MODES == (
        "strict_chat", "web_chat", "chat", "plan",
        "code", "semi_auto", "auto", "heartbeat", "bypass",
    )


@pytest.mark.parametrize("raw,expected", [
    ("strict_chat", "strict_chat"),
    ("chat", "chat"),
    ("CHAT", "chat"),            # case-insensitive
    ("  code  ", "code"),        # trimmed
    ("semiauto", "semi_auto"),   # legacy frontend id -> canonical
    ("orchestra", "code"),       # Stable-only legacy -> safe default
    ("bogus", "code"),           # unknown -> default
    ("", "code"),                # empty -> default
    (None, "code"),              # None -> default
])
def test_normalize_interaction_mode(raw, expected):
    assert normalize_interaction_mode(raw) == expected


def test_availability_strict_chat_is_empty():
    assert availability_tiers("strict_chat") == frozenset()


def test_availability_web_chat_is_net_read_search_plus_image_gen_only():
    # websearch (2026-11-14): web chat keeps web search -- it is that mode's purpose.
    assert availability_tiers("web_chat") == frozenset(
        {Tier.NET_READ, Tier.NET_SEARCH, Tier.IMAGE_GEN})


def test_availability_chat_adds_read_but_not_edit_or_execute():
    tiers = availability_tiers("chat")
    assert Tier.READ in tiers and Tier.NET_READ in tiers
    assert Tier.EDIT not in tiers and Tier.EXECUTE not in tiers and Tier.NET_EGRESS not in tiers


def test_availability_plan_exposes_edit_not_execute():
    # C2 F2 (spec sec.4.1; ADR-029 tripwire EVOLUTION -- supersedes the pre-F2 "no edit tier"
    # assertion): PLAN's AXIS-1 gains the EDIT tier so file_write REACHES the engine, where
    # _check_plan_mode_block narrows it to <workspace>/plans/ (the realpath-contained carve-out).
    # PLAN never exposes EXECUTE (no bash/repl).
    tiers = availability_tiers("plan")
    assert Tier.READ in tiers and Tier.NET_READ in tiers
    assert Tier.EDIT in tiers
    assert Tier.EXECUTE not in tiers
    # webfinish H4: plan reads a page after asking (NET_FETCH); remote_trigger's
    # NET_EGRESS stays out.
    assert Tier.NET_FETCH in tiers
    assert Tier.NET_EGRESS not in tiers


def test_net_fetch_posture_matches_egress_in_every_mode():
    # One posture for both web-reaching tiers: card except auto / bypass.
    for mode in ("code", "semi_auto", "plan", "auto", "bypass", "heartbeat", "bogus", None):
        assert approval_posture(mode, Tier.NET_FETCH) == approval_posture(mode, Tier.NET_EGRESS)
    assert approval_posture("plan", Tier.NET_FETCH) == "card"
    assert approval_posture("bypass", Tier.NET_FETCH) == "auto"


def test_availability_code_and_bypass_are_all_tiers():
    assert availability_tiers("code") == frozenset(Tier)
    assert availability_tiers("bypass") == frozenset(Tier)


def test_approval_reads_always_auto():
    for mode in CANONICAL_MODES:
        assert approval_posture(mode, Tier.READ) == "auto"
        assert approval_posture(mode, Tier.NET_READ) == "auto"


def test_approval_code_cards_every_gated_tier():
    for tier in (Tier.EDIT, Tier.EXECUTE, Tier.NET_EGRESS):
        assert approval_posture("code", tier) == "card"


def test_approval_semi_auto_auto_edits_but_cards_execute_and_egress():
    assert approval_posture("semi_auto", Tier.EDIT) == "auto"
    assert approval_posture("semi_auto", Tier.EXECUTE) == "card"
    assert approval_posture("semi_auto", Tier.NET_EGRESS) == "card"


def test_approval_auto_runs_every_gated_tier():
    # ADR-053 (LA 2026-07-04): AUTO auto-runs the gated tiers NOW, ahead of the A3 guardrail-LLM
    # -- tripwire EVOLVED per ADR-029 (supersedes the C2 safe-degrade-to-card interim). The repl
    # requires_approval veto (bypass-only override), the sec.3.4 BLOCK floors, and the config
    # never_auto carve-out are enforced in the permission engine, NOT here (same division as
    # bypass -- see test_axis2_approval.py for those).
    for tier in (Tier.EDIT, Tier.EXECUTE, Tier.NET_EGRESS):
        assert approval_posture("auto", tier) == "auto"


def test_web_search_asks_in_the_approval_modes_quiet_in_auto_and_bypass():
    # websearch (2026-11-14; tripwire EVOLVED per ADR-029 -- web_search was a
    # never-card NET_READ): asked like Claude Code's WebSearch in every mode but
    # auto / bypass / the unattended heartbeat; an unknown mode asks.
    for mode in ("code", "semi_auto", "plan", "web_chat", "chat", "bogus", None):
        assert approval_posture(mode, tool_tier("web_search")) == "card", mode
    for mode in ("auto", "bypass", "heartbeat"):
        assert approval_posture(mode, tool_tier("web_search")) == "auto", mode


def test_approval_bypass_auto_runs_every_gated_tier():
    # The sec.3.4 BLOCK floor + repl veto are enforced in the permission engine, NOT here.
    for tier in (Tier.EDIT, Tier.EXECUTE, Tier.NET_EGRESS):
        assert approval_posture("bypass", tier) == "auto"


@pytest.mark.parametrize("tool,tier", [
    ("file_read", Tier.READ), ("glob", Tier.READ), ("grep", Tier.READ),
    ("file_write", Tier.EDIT), ("file_edit", Tier.EDIT), ("file_delete", Tier.EDIT),
    ("notebook_edit", Tier.EDIT), ("soul_write", Tier.EDIT),
    ("role_write", Tier.EXECUTE),   # persona-c2a fix2: asks in semi_auto, like makeup_write
    ("bash", Tier.EXECUTE), ("powershell", Tier.EXECUTE), ("repl", Tier.EXECUTE),
    ("web_search", Tier.NET_SEARCH), ("web_fetch", Tier.NET_FETCH),
])
def test_tool_tier_table(tool, tier):
    assert tool_tier(tool) == tier


@pytest.mark.parametrize("tool,tier", [
    # Consequential-capable tools must be tiered so AXIS-1 excludes them from restricted modes.
    ("mcp", Tier.EXECUTE),
    ("task_create", Tier.EXECUTE), ("task_update", Tier.EXECUTE),
    ("cron_schedule", Tier.EXECUTE),
    ("config", Tier.EXECUTE),                  # writes yolo flag + guardrail selector -> EXECUTE
    ("remote_trigger", Tier.NET_EGRESS),
    ("list_mcp_resources", Tier.NET_READ), ("read_mcp_resource", Tier.NET_READ),
    ("enter_worktree", Tier.EDIT), ("exit_worktree", Tier.EDIT),
    ("team_create", Tier.EDIT), ("team_delete", Tier.EDIT),
])
def test_consequential_tools_are_tiered(tool, tier):
    assert tool_tier(tool) == tier


def test_config_cards_in_semi_auto_not_auto():
    # Load-bearing: config writes feature_flags.agentic_auto_approve + the guardrail selector.
    # As EXECUTE it CARDS in semi_auto (the model cannot silently disable its own brakes);
    # if it were EDIT, semi_auto would auto-apply the write.
    assert tool_tier("config") is Tier.EXECUTE
    assert approval_posture("semi_auto", tool_tier("config")) == "card"


@pytest.mark.parametrize("tool", [
    "todo_write", "ask_user_question", "skill", "sleep", "structured_output", "brief",
    "enter_plan_mode", "exit_plan_mode", "tool_search",
    "task_get", "task_list", "task_output", "task_stop",   # status reads + de-escalation
])
def test_benign_control_tools_are_ungated(tool):
    assert tool_tier(tool) is None
    assert tool in UNGATED_CONTROL_TOOLS


def test_relay_tool_names():
    assert RELAY_TOOL_NAMES == frozenset({"send_message", "agent"})


def test_heartbeat_reads_only_until_a3():
    # Unattended: a card no human answers stalls it -> consequential tiers UNAVAILABLE until A3.
    tiers = availability_tiers("heartbeat")
    assert Tier.READ in tiers and Tier.NET_READ in tiers
    assert Tier.EDIT not in tiers and Tier.EXECUTE not in tiers and Tier.NET_EGRESS not in tiers


def test_is_tool_available_fail_closed():
    # Relay + benign control: available in every mode incl. strict_chat.
    assert is_tool_available("send_message", "strict_chat") is True
    assert is_tool_available("todo_write", "strict_chat") is True
    # Tiered consequential: excluded from restricted modes, available in code.
    assert is_tool_available("mcp", "strict_chat") is False
    assert is_tool_available("config", "chat") is False
    assert is_tool_available("config", "code") is True
    assert is_tool_available("file_read", "chat") is True       # READ tier in chat
    assert is_tool_available("file_read", "strict_chat") is False
    # Unknown / unclassified non-benign tool -> fail-closed (treated as EXECUTE).
    assert is_tool_available("some_future_tool", "strict_chat") is False
    assert is_tool_available("some_future_tool", "code") is True   # EXECUTE in code (cards downstream)
