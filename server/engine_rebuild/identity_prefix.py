"""
Rebuild Prompt Engine -- Session Identity Prefix
=================================================
Selects the session-type identity prefix string based on how the session
was initiated.  Three variants: interactive IDE session, agent SDK with a
preset system prompt appended, or standalone agent SDK (no IDE, no preset).

The prefix is the opening 1-3 sentences of the compiled system prompt.
The assembler concatenates it with the parameterised identity line
(agent name, provider, model, project root) that follows.

Pure logic module -- no I/O, no side effects at import time.
"""

from __future__ import annotations

import enum

from server.engine_rebuild.persona_copy import CONVERSATIONAL_IDENTITY_PREFIX


# ---------------------------------------------------------------------------
# Session entry classification
# ---------------------------------------------------------------------------

class SessionEntryKind(enum.Enum):
    """How the current session was initiated."""

    INTERACTIVE = "interactive"
    SDK_PRESET = "sdk_preset"
    SDK_STANDALONE = "sdk_standalone"


def detect_session_kind(
    is_interactive: bool,
    has_append_prompt: bool,
) -> SessionEntryKind:
    """Determine the session entry kind from runtime flags.

    Parameters
    ----------
    is_interactive:
        ``True`` when the session is running inside the HyperRelay IDE
        with a human user present.  This flag takes priority -- an
        interactive session is always INTERACTIVE regardless of whether
        an append prompt exists.
    has_append_prompt:
        ``True`` when the caller supplied an additional system prompt to
        be appended (typical of agent SDK preset configurations).
    """
    if is_interactive:
        return SessionEntryKind.INTERACTIVE
    if has_append_prompt:
        return SessionEntryKind.SDK_PRESET
    return SessionEntryKind.SDK_STANDALONE


# ---------------------------------------------------------------------------
# Identity prefix text
# ---------------------------------------------------------------------------
# INTERACTIVE prefix: Adapted from the Stable engine's V2 identity pattern
# (prompt_builder.py line 781).  Clean -- freely reusable.
#
# SDK_PRESET / SDK_STANDALONE prefixes:
# BCG: Intent -- Identify the model as operating within an SDK automation
# context, distinguishing between a preset-augmented session and a fully
# standalone one so that downstream instructions can adjust scope.

_PREFIX_INTERACTIVE: str = (
    "You are HyperRelay, a multi-model agentic IDE running an interactive "
    "session.  A human user is present and will review your output, approve "
    "tool invocations, and steer the conversation."
)

_PREFIX_SDK_PRESET: str = (
    "You are an automated agent operating through HyperRelay's SDK "
    "interface.  A preset system prompt has been appended by the caller "
    "to scope your behaviour for this task."
)

_PREFIX_SDK_STANDALONE: str = (
    "You are an automated agent running standalone through HyperRelay's "
    "SDK interface.  No preset prompt has been supplied and no interactive "
    "user is present -- operate autonomously within the boundaries of your "
    "configured permissions."
)

_PREFIX_MAP: dict[SessionEntryKind, str] = {
    SessionEntryKind.INTERACTIVE: _PREFIX_INTERACTIVE,
    SessionEntryKind.SDK_PRESET: _PREFIX_SDK_PRESET,
    SessionEntryKind.SDK_STANDALONE: _PREFIX_SDK_STANDALONE,
}


def get_identity_prefix(kind: SessionEntryKind, conversational: bool = False) -> str:
    """Return the identity prefix text for the given session kind.

    ``conversational=True`` (CAPA-1 F1) selects the conversational INTERACTIVE
    variant -- no "agentic IDE" framing, no tool-approval claim -- and applies
    ONLY to the INTERACTIVE kind: SDK sessions have no interaction-mode concept,
    so both SDK prefixes are returned unchanged regardless of the flag.  The
    default ``False`` keeps every pre-CAPA caller byte-identical.

    Raises :class:`KeyError` if *kind* is not a recognised
    :class:`SessionEntryKind` member (should never happen with a valid enum).
    """
    if conversational and kind is SessionEntryKind.INTERACTIVE:
        return CONVERSATIONAL_IDENTITY_PREFIX
    return _PREFIX_MAP[kind]
