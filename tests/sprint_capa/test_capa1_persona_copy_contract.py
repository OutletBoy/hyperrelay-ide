"""
CAPA-1 contract test -- conversational persona copy.

Source-introspection guard on server/engine_rebuild/persona_copy.py.  It does
NOT exercise the assembler; it pins the three exported system-prompt strings to
the content contract they were authored against, so a later edit cannot quietly
reintroduce the coding-IDE persona the conversational modes are meant to drop.

Contract enforced:
  * the three names exist and are non-empty strings;
  * the base intro (and the search variant, which is the same persona) carry
    none of the coding / project-steering vocabulary that would pull a plain
    conversation back toward work;
  * the search variant advertises that it can search the web;
  * the read-note names its read-only nature and its inability to edit or run;
  * all three strings are ASCII-only and free of exclamation marks (tone).

The absence list is deliberately scoped to the contract's MUST-NOTs.  'file'
is on it, which is exactly why the read-note -- which legitimately talks about
reading workspace files -- is excluded from the absence check.
"""

from server.engine_rebuild.persona_copy import (
    CHAT_READ_AFFORDANCE_NOTE,
    CONVERSATIONAL_IDENTITY_PREFIX,
    CONVERSATIONAL_INTRO,
    CONVERSATIONAL_INTRO_WEB_SEARCH,
)

# Vocabulary that would betray coding-IDE steering in a conversational persona.
# Each entry maps 1:1 to a MUST-NOT in the content contract; kept lowercase and
# matched as a case-insensitive substring.
STEERING_VOCAB = (
    "codebase",
    "repository",
    "your project",
    "the code",
    "terminal",
    "file",
)

# The two persona strings that must stay free of steering vocab.  The read-note
# is intentionally absent here: it is contractually allowed to mention files.
PERSONA_STRINGS = (
    ("CONVERSATIONAL_INTRO", CONVERSATIONAL_INTRO),
    ("CONVERSATIONAL_INTRO_WEB_SEARCH", CONVERSATIONAL_INTRO_WEB_SEARCH),
)

ALL_STRINGS = (
    ("CONVERSATIONAL_INTRO", CONVERSATIONAL_INTRO),
    ("CONVERSATIONAL_INTRO_WEB_SEARCH", CONVERSATIONAL_INTRO_WEB_SEARCH),
    ("CHAT_READ_AFFORDANCE_NOTE", CHAT_READ_AFFORDANCE_NOTE),
)


def test_all_three_exports_exist_and_non_empty():
    for name, value in ALL_STRINGS:
        assert isinstance(value, str), f"{name} must be a str"
        assert value.strip(), f"{name} must be non-empty"


def test_base_and_search_carry_no_steering_vocabulary():
    for name, value in PERSONA_STRINGS:
        lowered = value.lower()
        for banned in STEERING_VOCAB:
            assert banned not in lowered, (
                f"{name} contains steering vocabulary {banned!r}; the "
                "conversational persona must not pull toward work/code"
            )


def test_search_variant_advertises_web_search():
    lowered = CONVERSATIONAL_INTRO_WEB_SEARCH.lower()
    assert "search the web" in lowered, (
        "CONVERSATIONAL_INTRO_WEB_SEARCH must state that it can search the web"
    )


def test_read_note_names_read_only_and_no_edit_or_run():
    lowered = CHAT_READ_AFFORDANCE_NOTE.lower()
    assert "read-only" in lowered, "read-note must name its read-only nature"
    assert "edit" in lowered, "read-note must state it cannot edit"
    assert "run" in lowered, "read-note must state it cannot run anything"


def test_all_strings_are_ascii_and_have_no_exclamation_marks():
    for name, value in ALL_STRINGS:
        assert value.isascii(), f"{name} must be ASCII-only"
        assert "!" not in value, f"{name} must contain no exclamation marks"


def test_conversational_identity_prefix_exists_and_non_empty():
    assert isinstance(CONVERSATIONAL_IDENTITY_PREFIX, str), (
        "CONVERSATIONAL_IDENTITY_PREFIX must be a str"
    )
    assert CONVERSATIONAL_IDENTITY_PREFIX.strip(), (
        "CONVERSATIONAL_IDENTITY_PREFIX must be non-empty"
    )


def test_conversational_identity_prefix_carries_no_ide_or_agentic_framing():
    lowered = CONVERSATIONAL_IDENTITY_PREFIX.lower()
    for banned in ("ide", "agentic", "approve"):
        assert banned not in lowered, (
            f"CONVERSATIONAL_IDENTITY_PREFIX must not contain {banned!r}; "
            "the conversational identity line carries no coding-environment "
            "or tool-approval framing"
        )


def test_conversational_identity_prefix_is_ascii_and_no_exclamation_marks():
    assert CONVERSATIONAL_IDENTITY_PREFIX.isascii(), (
        "CONVERSATIONAL_IDENTITY_PREFIX must be ASCII-only"
    )
    assert "!" not in CONVERSATIONAL_IDENTITY_PREFIX, (
        "CONVERSATIONAL_IDENTITY_PREFIX must contain no exclamation marks"
    )
