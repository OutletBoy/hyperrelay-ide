"""Sprint 12.7 K4 -- /compact chip toolbar integration tripwires.

Locks the contract from `docs/superpowers/specs/2026-05-22-k4-compact-chip-design.md`:

- Test 1: bootstrap.js defines window.compactConversation = function() {} (binding-gap defense per HOTFIX-relaylock-3 e18ac6a).
- Test 2: js/ui/system-commands.js exists and exposes window.SystemCommands.
- Test 3: system-commands.js registers the /compact entry with the expected description.
- Test 4: skill-commands.js consumes window.SystemCommands.getSystemCommands().
- Test 5: skill-commands.js does NOT use direct input.value /compact matching (Mutant Proof per spec §4 -- locks the registry.action dispatch contract).
- Test 6: index.html chip-compact onclick contract preserved (window-bound invocation via typeof guard).

All are Tier B (static-text only); no DOM execution.  Live behavioral
verification is the LA-fired smoke recipe in spec §5.3.
"""
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]

BOOTSTRAP_JS = REPO_ROOT / "js" / "bootstrap.js"
SYSTEM_COMMANDS_JS = REPO_ROOT / "js" / "ui" / "system-commands.js"
SKILL_COMMANDS_JS = REPO_ROOT / "js" / "ui" / "skill-commands.js"
INDEX_HTML = REPO_ROOT / "index.html"
COMPACT_CHIP_GUIDE = REPO_ROOT / "docs" / "Master-Project-Guide" / "rebuild" / "frontend" / "compact-chip.md"


def test_window_compact_conversation_binding_present():
    """Test 1: bootstrap.js MUST define window.compactConversation as a window-bound assignment.

    HOTFIX-relaylock-3 (e18ac6a) lesson: ES6 module-scoped function names
    are invisible to inline `onclick=` attributes running in global scope.
    The explicit `window.` assignment is defense-in-depth across script-
    loader changes.  Locks the contract literally.
    """
    js = BOOTSTRAP_JS.read_text(encoding="utf-8")
    assert "window.compactConversation =" in js, (
        "bootstrap.js MUST contain literal text `window.compactConversation =` "
        "(NOT `function compactConversation()` module-scoped form).  "
        "See K4 design spec §3.2 + HOTFIX-relaylock-3 e18ac6a."
    )


def test_system_commands_module_exists_and_exports():
    """Test 2: js/ui/system-commands.js MUST exist and expose window.SystemCommands."""
    assert SYSTEM_COMMANDS_JS.exists(), (
        "js/ui/system-commands.js MUST exist.  See K4 design spec §3.1."
    )
    js = SYSTEM_COMMANDS_JS.read_text(encoding="utf-8")
    assert "window.SystemCommands" in js, (
        "system-commands.js MUST bind its API to window.SystemCommands "
        "(IIFE pattern; skill-commands.js consumes via window global).  "
        "See K4 design spec §3.1."
    )
    assert "getSystemCommands" in js, (
        "system-commands.js MUST expose getSystemCommands (the registry "
        "accessor).  See K4 design spec §3.1."
    )


def test_system_commands_registers_compact_entry():
    """Test 3: system-commands.js MUST register the /compact entry with expected name + description."""
    js = SYSTEM_COMMANDS_JS.read_text(encoding="utf-8")
    # Registered name (without leading slash, matching skill-commands.js _render convention)
    assert "'compact'" in js or '"compact"' in js, (
        "system-commands.js MUST register the 'compact' entry name "
        "(without leading slash; the dropdown renderer prefixes /).  "
        "See K4 design spec §3.1."
    )
    assert "compact conversation history" in js, (
        "system-commands.js MUST register the 'compact conversation history' "
        "description for the /compact entry.  See K4 design spec §3.1."
    )


def test_skill_commands_consumes_system_commands():
    """Test 4: skill-commands.js MUST consume window.SystemCommands.getSystemCommands()."""
    js = SKILL_COMMANDS_JS.read_text(encoding="utf-8")
    assert "window.SystemCommands" in js, (
        "skill-commands.js MUST reference window.SystemCommands "
        "to merge system commands into the dropdown.  See K4 design spec §3.1."
    )
    assert "getSystemCommands" in js, (
        "skill-commands.js MUST call getSystemCommands() to retrieve "
        "the system registry.  See K4 design spec §3.1."
    )


def test_dispatcher_uses_registry_action_not_input_prefix_match():
    """Test 5: §17.1 Mutant Proof -- forbidden patterns that would bypass the registry.

    Per spec §4.2 Mutant Proof: a regression where the dispatcher fires
    compactConversation() based on direct input.value matching (startsWith
    / includes / exact-equality against the literal '/compact' string)
    would (a) break the registry composition pattern and (b) over-fire on
    typo inputs like '/compactor'.  This test locks the forbidden
    patterns; PASSES on correct registry-action dispatch and FAILS on
    the mutant variant.

    These literal substrings would only appear if a future maintainer
    "fixes" what they perceive as a missing input-text exact-match.
    """
    js = SKILL_COMMANDS_JS.read_text(encoding="utf-8")
    forbidden_substrings = [
        "_inputEl.value.trim().startsWith('/compact",
        '_inputEl.value.trim().startsWith("/compact',
        "_inputEl.value === '/compact'",
        '_inputEl.value === "/compact"',
        "_inputEl.value.includes('/compact",
        '_inputEl.value.includes("/compact',
    ]
    for pattern in forbidden_substrings:
        assert pattern not in js, (
            f"FORBIDDEN PATTERN in skill-commands.js: {pattern!r}.  "
            f"Slash command dispatch MUST route through entry.action() callback, "
            f"NOT direct input.value matching against literal '/compact'.  "
            f"See K4 design spec §3.3 + §4 Mutant Proof."
        )


def test_index_html_chip_onclick_contract_preserved():
    """Test 6: index.html chip-compact button onclick contract MUST remain stable.

    Locks the existing chip's defensive window-binding invocation:
    `if(typeof compactConversation==='function'){compactConversation()}`.
    K4 does NOT modify index.html; this test catches accidental drift.
    """
    html = INDEX_HTML.read_text(encoding="utf-8")
    assert 'id="chip-compact"' in html, (
        "index.html MUST retain the chip-compact button at the composer-chips row.  "
        "K4 does NOT modify index.html; the chip was already in place from "
        "a prior pre-K4 placement.  See K4 design spec §3.1 (no-index.html-touch boundary)."
    )
    assert "typeof compactConversation==='function'" in html or \
           'typeof compactConversation==="function"' in html, (
        "index.html chip-compact onclick MUST use the defensive "
        "`if(typeof compactConversation==='function')` guard pattern.  "
        "This is the window-binding consumer of the contract locked by Test 1."
    )


def test_compact_chip_guide_has_five_sections():
    """Test 7: compact-chip.md MUST retain the 5-section minimal template structure.

    Per K4 design spec §3.1 + CQ-F5 (filed 2026-05-22): the module guide
    uses the 5-section minimal template (K4-Prep `bootstrap.md` precedent +
    universal-documentation-contracts.md §4 placeholder-fill prohibition).
    A regression that silently drops a section header (or adds a 6th section
    in violation of the 5-section choice) would not be caught by manual
    review.  This tripwire locks the structure: all 5 H2s must be present;
    test does not assert their order or absence-of-additional H2s -- only
    that the 5 required headings exist.
    """
    md = COMPACT_CHIP_GUIDE.read_text(encoding="utf-8")
    for h2 in [
        "## Purpose",
        "## Public Interface",
        "## Dependencies",
        "## Known Limitations",
        "## See Also",
    ]:
        assert h2 in md, (
            f"compact-chip.md missing required section: {h2!r}.  "
            f"See K4 design spec §3.1 + CQ-F5 for the 5-section minimal "
            f"template contract."
        )
