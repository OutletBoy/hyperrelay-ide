"""CAPA-1 F1 + F2 folds (2026-07-15; Helper severity dissent, Planner-accepted).

F1: the IDENTITY PREFIX -- the prompt's opening and strongest signal -- must not
contradict the conversational persona. Pre-fold, strict_chat opened with
"a multi-model agentic IDE ... approve tool invocations": work framing + a
factually false claim in a zero-tool mode. The fix threads the profile into the
identity choice; agentic modes + both SDK kinds stay byte-identical.

F2: web_search_hygiene must not render in strict_chat (no search exists there);
web_chat and chat keep it (the searching conversational modes).

Oracle: the CAPA spec sec-2/sec-3 intent (the LA's defect: conversational modes
must not carry coding-IDE framing) -- never the implementation (ADR-022).
"""
from __future__ import annotations

import pytest

from server.engine_rebuild.assembler import PromptCompilationConfig, assemble
from server.engine_rebuild.identity_prefix import (
    SessionEntryKind,
    get_identity_prefix,
)


def _cfg(mode, cap=False, session_context=None):
    return PromptCompilationConfig(
        agent_name="T", agent_id="t", provider="anthropic",
        model="claude-opus-4-8", project_root=".", relay_dir="",
        enabled_tools=(), session_context=session_context or {},
        interaction_mode=mode, web_search_capable=cap,
    )


def _identity_segment(mode, cap=False):
    return assemble(_cfg(mode, cap)).segments[0]


# ---------------------------------------------------------------------------
# F1 -- conversational identity (the mutant: an unconditional agentic prefix
# in a conversational mode FAILS these)
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("mode", ["strict_chat", "web_chat", "chat"])
def test_conversational_identity_carries_no_ide_or_approval_claim(mode):
    seg = _identity_segment(mode)
    assert "agentic IDE" not in seg, (
        f"{mode}: the identity prefix must not assert 'agentic IDE' -- the "
        "opening line would contradict the conversational persona (F1b).")
    assert "approve tool invocations" not in seg, (
        f"{mode}: the identity prefix must not claim tool approvals -- factually "
        "false in a conversational mode (F1a).")


@pytest.mark.parametrize("mode", ["code", "semiauto", "auto", "plan", "bypass"])
def test_agentic_identity_prefix_unchanged(mode):
    seg = _identity_segment(mode)
    assert "You are HyperRelay, a multi-model agentic IDE" in seg, (
        f"{mode}: the agentic identity prefix must be byte-identical to pre-CAPA.")


def test_sdk_kinds_ignore_the_conversational_flag():
    """SDK sessions have no interaction-mode concept -- the flag is a no-op."""
    for kind in (SessionEntryKind.SDK_PRESET, SessionEntryKind.SDK_STANDALONE):
        assert get_identity_prefix(kind, conversational=True) == \
            get_identity_prefix(kind, conversational=False), (
            f"{kind}: SDK prefixes must be unaffected by the conversational flag.")


def test_interactive_default_flag_is_agentic():
    """The default (no flag) is the agentic prefix -- pre-CAPA callers unchanged."""
    assert "agentic IDE" in get_identity_prefix(SessionEntryKind.INTERACTIVE)


# ---------------------------------------------------------------------------
# F2 -- web_search_hygiene: absent in strict_chat, present in the searchers
# (the mutant: an always-on hygiene block FAILS the strict_chat assertion;
# an over-broad drop FAILS the web_chat/chat assertions)
# ---------------------------------------------------------------------------

def _joined(mode, cap=False):
    return " ".join(assemble(_cfg(mode, cap)).segments)


def test_strict_chat_drops_web_search_hygiene():
    assert "Searching the Web" not in _joined("strict_chat"), (
        "strict_chat has no search -- the hygiene block is dead weight there (F2).")


@pytest.mark.parametrize("mode", ["web_chat", "chat", "code"])
def test_searching_modes_keep_web_search_hygiene(mode):
    assert "Searching the Web" in _joined(mode, cap=True), (
        f"{mode}: the hygiene block must still render (only strict_chat drops it).")
