"""timeout_config.py -- the user's ceilings, not ours.

Every timeout in this codebase used to be a constant somebody chose once. Some of
them abort real work mid-run: a long test suite under the repl tool, a build under
bash, a question card the user stepped away from. The LA hit the repl tool's
60-second ceiling during a live test; raising the floor to three minutes
(3d945854) moved the number but left the decision with us. This module moves the
decision to the user, including the decision to have no ceiling at all.

THREE PIECES, deliberately small (anti-monolith):
  * TIMEOUT_ENTRIES -- the registry. One frozen row per surfaced ceiling, carrying
    the shipped default and the words the panel shows. This is the SINGLE source
    of every shipped default: consumers hold no literal of their own, so a default
    and its label cannot drift apart the way the terminal route's ``60`` and its
    "60 seconds" error string did before they were named together.
  * resolve_timeout -- the ONE resolver. Consumers call this and nothing else. No
    consumer reads the JSON, so a future entry cannot invent its own idea of the
    persistence shape; when the storage format changes, it changes here once.
  * load/save_timeout_overrides -- the persistence, mirroring a3_config: a small
    JSON file of its own in the relay dir, atomic write, fail-safe read.

THE UNBOUNDED STATE. "No limit" is a STATE, not a large number. It persists as its
own token (``NO_LIMIT``) and resolves to ``None`` -- which is already what the
standard library means by unbounded at every consumer shape this module feeds:
``subprocess.run(timeout=None)``, ``asyncio.wait_for(timeout=None)``,
``httpx.Timeout(read=None)``. So consumers need no branch, and a user cannot
stumble into unbounded by typing a big number: 999999999 stays 999999999 and the
run still ends. Reaching unbounded takes a distinct, deliberate control.

FAIL-SAFE READ (mirrors a3_config.load_a3_config). A missing, unreadable, or
corrupt file reads as NO overrides -- every entry falls back to its shipped
default, and nothing raises. A bad config file must not brick the app. Garbage is
dropped ROW BY ROW rather than wholesale: one unparseable entry must not discard
the user's other choices.

PROTECTED-CONFIG DISCIPLINE (the a3_config pattern, applied here). Two independent
layers keep the AGENT from writing the user's ceilings:
  PRIMARY (structural): this state lives in its own file, ``tool_timeouts.json``,
    in the out-of-workspace relay dir, written ONLY by the human Settings route.
    The agent-facing config tool (tools/config_tool.py) resolves exactly one path
    -- ``<working_dir>/relay/config.json`` -- so it cannot address this file at
    all. The same structural separation a3_config records as live-smoke-proven.
  DEFENSE-IN-DEPTH: these keys ride the ``security.`` namespace via
    TIMEOUT_CONFIG_PREFIX, which permission_engine's _PROTECTED_CONFIG_PREFIXES
    already cards never_auto -- so even a future surface that mapped config keys
    onto this file would inherit a card, not an auto-write. No new prefix is
    added; reusing the sealed one IS the mechanism.
The write tools remain a third consideration and are honestly NOT a wall here:
any shell tool can in principle write any path. What bounds that is the same thing
that bounds it for a3_overseer.json -- the relay dir sits outside the workspace,
so a write there is an out-of-workspace reach the confinement guard cards.
"""
from __future__ import annotations

import json
import logging
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Optional, Union

_log = logging.getLogger(__name__)

__all__ = [
    "NO_LIMIT",
    "TIMEOUT_ENTRIES",
    "TIMEOUT_CONFIG_PREFIX",
    "TimeoutEntry",
    "effective_timeouts",
    "entry_for",
    "load_timeout_overrides",
    "resolve_timeout",
    "save_timeout_overrides",
    "stated_timeout",
]

_CONFIG_FILENAME = "tool_timeouts.json"

# The persisted token for the unbounded state. A string, so it can never be
# confused with a duration: JSON has no way to read "none" as a number, and a
# reader that expected a number gets an obvious type error rather than a silent
# zero. Resolves to None -- see the module docstring.
NO_LIMIT = "none"

# The settings namespace. Riding the sealed ``security.`` prefix means
# permission_engine's _PROTECTED_CONFIG_PREFIXES carve-out already denies
# agent-driven config writes to these keys. This constant is the single source
# the route and the tests anchor on (the a3_config convention).
TIMEOUT_CONFIG_PREFIX = "security.tool_timeouts."


@dataclass(frozen=True)
class TimeoutEntry:
    """One surfaced ceiling.

    ``label`` and ``help_text`` are the user's language, never the constant's
    name: the panel says "Python code runs", not "_DEFAULT_TIMEOUT_SEC". ``tier``
    is 1 for the ceilings that block real work and 2 for the rest; tier 3 -- the
    internal liveness probes -- has no entry here at all, which is the whole
    point of that classification.
    """

    key: str
    label: str
    help_text: str
    default_timeout_seconds: float
    tier: int


# ---------------------------------------------------------------------------
# THE REGISTRY
#
# Every default below is the value that shipped before this slice, unchanged.
# This slice makes the ceilings adjustable; it does not re-tune them. The
# tripwire at tests/sprint_timeouts/test_timeout_census_tripwire.py holds the
# tree to this table: a timeout that is neither here nor deliberately excluded
# there fails the suite.
# ---------------------------------------------------------------------------

TIMEOUT_ENTRIES: tuple[TimeoutEntry, ...] = (
    # -- TIER 1: the ceilings that stop work mid-run -------------------------
    TimeoutEntry(
        key="repl",
        label="Python code runs",
        help_text=(
            "How long a single run of Python code may take before it is stopped. "
            "Raise this if long test suites or data jobs are being cut off."
        ),
        default_timeout_seconds=300,
        tier=1,
    ),
    TimeoutEntry(
        key="bash",
        label="Bash commands",
        help_text=(
            "How long one bash command may run before it is stopped. Builds and "
            "installs are the usual reason to raise it."
        ),
        default_timeout_seconds=180,
        tier=1,
    ),
    TimeoutEntry(
        key="powershell",
        label="PowerShell commands",
        help_text="How long one PowerShell command may run before it is stopped.",
        default_timeout_seconds=180,
        tier=1,
    ),
    TimeoutEntry(
        key="terminal",
        label="Terminal panel commands",
        help_text=(
            "How long a command you type into the terminal panel may run before "
            "it is stopped. This is the panel you drive by hand, not the agent's."
        ),
        default_timeout_seconds=180,
        tier=1,
    ),
    TimeoutEntry(
        key="question",
        label="Waiting for your answer",
        help_text=(
            "How long the assistant waits when it has asked you a question before "
            "it gives up and moves on. Raise it if you often step away mid-turn."
        ),
        default_timeout_seconds=300,
        tier=1,
    ),
    # -- TIER 2: behavior-visible, but not what blocks work ------------------
    # COVERAGE IS NAMED IN THE LABEL ON PURPOSE. This reaches the providers whose
    # streams build their own HTTP client: DeepSeek, OpenAI, the Responses API,
    # and xAI. It does NOT reach Anthropic or Gemini-direct, whose streams go
    # through the official vendor SDKs (`import anthropic`, `from google import
    # genai`) and carry no timeout of ours to move -- verified at source, both
    # files contain zero timeout references. Generic copy here would promise
    # coverage the control does not have, which is CLAUDE.md sec-14's
    # silent-capability-gap anti-pattern pointed at a user. Wiring those two SDKs
    # is real multi-provider streaming work (sec-4.7.6 bright line, Full SDD) and
    # is queued as its own slice; until it lands, the label tells the truth.
    TimeoutEntry(
        key="llm_stream_read",
        label="Waiting for a model to respond (OpenAI, DeepSeek, xAI)",
        help_text=(
            "How long to wait for more of a model's answer before giving up on the "
            "connection. Reasoning models can think for minutes before the first "
            "word appears. This is the waiting time only; connecting has its own "
            "short internal limit that stays fixed. Google models served through "
            "Vertex AI are adjusted separately, by the Vertex AI responses setting "
            "below. Anthropic models, and Gemini models used directly rather than "
            "through Vertex, have no setting here or anywhere: those connections "
            "are managed by each vendor's own library, which applies its own limit."
        ),
        default_timeout_seconds=900,
        tier=2,
    ),
    TimeoutEntry(
        key="web_fetch_read",
        label="Fetching a web page",
        help_text=(
            "How long to wait for a page to send its content once it has answered. "
            "Applies per redirect hop. Connecting to an unreachable host has its "
            "own short internal limit that stays fixed, so a dead address still "
            "fails fast no matter what you set here."
        ),
        default_timeout_seconds=180,
        tier=2,
    ),
    TimeoutEntry(
        key="web_search_read",
        label="Web search results",
        help_text=(
            "How long to wait for a web search to come back with results. Same "
            "split as above: only the waiting time is yours. It covers every "
            "search the AI runs as a tool, Anthropic models included. In auto and "
            "bypass, OpenAI and xAI models search inside their own reply instead, "
            "so 'Waiting for a model to respond' covers those."
        ),
        default_timeout_seconds=60,
        tier=2,
    ),
    TimeoutEntry(
        key="vertex_stream",
        label="Vertex AI responses",
        help_text="How long to wait for a response from a model served through Vertex AI.",
        default_timeout_seconds=120,
        tier=2,
    ),
    TimeoutEntry(
        key="a3_review",
        label="Overseer review",
        help_text=(
            "How long the overseer may take to review an action before the action "
            "is handed to you instead. Kept short on purpose: a slow reviewer sits "
            "in front of work you are waiting on, so raising it makes every "
            "reviewed action feel slower."
        ),
        default_timeout_seconds=20,
        tier=2,
    ),
    TimeoutEntry(
        key="image_generation",
        label="Image generation",
        help_text="How long to wait for a generated image to come back.",
        default_timeout_seconds=180,
        tier=2,
    ),
    TimeoutEntry(
        key="external_ai_stream",
        label="Streaming helper calls",
        help_text=(
            "How long to wait for a streamed answer from a helper model call, such "
            "as a summary or a background assist."
        ),
        default_timeout_seconds=300,
        tier=2,
    ),
    TimeoutEntry(
        key="external_ai_nonstream",
        label="One-shot helper calls",
        help_text=(
            "How long to wait for a helper model call that returns all at once "
            "instead of streaming."
        ),
        default_timeout_seconds=120,
        tier=2,
    ),
)

_ENTRIES_BY_KEY: dict[str, TimeoutEntry] = {e.key: e for e in TIMEOUT_ENTRIES}


def entry_for(key: str) -> Optional[TimeoutEntry]:
    """The registry row for ``key``, or None when no such entry exists."""
    return _ENTRIES_BY_KEY.get(key)


# ---------------------------------------------------------------------------
# Persistence
# ---------------------------------------------------------------------------

def _config_path(relay_dir: str) -> Path:
    return Path(relay_dir or "./relay") / _CONFIG_FILENAME


def _shared_state():
    """The live app state, imported lazily.

    Lazy on purpose, mirroring protected_paths / grant_singleton / edit_log: the
    engine must not take a hard import on the route layer, and tests replace this
    single function rather than reaching into module globals."""
    from server.routes.shared_state import state
    return state


def _relay_dir(relay_dir: Optional[str]) -> str:
    if relay_dir is not None:
        return relay_dir
    try:
        return getattr(_shared_state(), "relay_dir", "") or ""
    except Exception:
        # Before the app binds a relay dir (early import, a bare unit test), there
        # is no persisted state to read -- the shipped defaults are the answer.
        return ""


def _coerce_value(raw) -> Union[float, str, None]:
    """Map one persisted value to a number, to NO_LIMIT, or to None (drop it).

    Dropping is per-row, not per-file: one garbage entry must not discard the
    user's other choices. Zero and negatives are garbage rather than a clever
    spelling of 'no limit' -- unbounded has its own token precisely so that a
    typo in a number field can never mean 'run forever'."""
    if isinstance(raw, str):
        return NO_LIMIT if raw.strip().lower() == NO_LIMIT else None
    if isinstance(raw, bool):
        return None
    if isinstance(raw, int) and raw > 0:
        return raw   # any size: an int too large for a float is still a number of seconds
    if isinstance(raw, float) and raw > 0 and math.isfinite(raw):
        return raw   # Infinity (JSON allows it) is garbage too: "no limit" is NO_LIMIT
    return None


def load_timeout_overrides(relay_dir: str) -> dict[str, Union[float, str]]:
    """The user's stored choices, keyed by registry key.

    Fail-safe: a missing, unreadable, corrupt, or wrong-shaped file reads as {}
    -- every entry then falls back to its shipped default. Never raises. Keys
    with no registry entry are ignored, so a retired entry leaves no ghost."""
    try:
        path = _config_path(relay_dir)
        if not path.exists():
            return {}
        with open(path, "r", encoding="utf-8-sig") as fh:
            data = json.load(fh)
        if not isinstance(data, dict):
            # Present-but-unreadable is unexpected in a way that absent is not, so
            # it leaves a forensic trail rather than silently resetting a choice
            # (the a3_config / grant-store convention).
            _log.warning(
                "tool timeout config present but not a JSON object (%s) -- "
                "falling back to the shipped defaults", path,
            )
            return {}
    except Exception as exc:
        _log.warning(
            "tool timeout config unreadable (%s) -- falling back to the shipped "
            "defaults", type(exc).__name__,
        )
        return {}

    out: dict[str, Union[float, str]] = {}
    for key, raw in data.items():
        if key not in _ENTRIES_BY_KEY:
            continue
        value = _coerce_value(raw)
        if value is not None:
            out[key] = value
    return out


def save_timeout_overrides(relay_dir: str, overrides: dict) -> None:
    """Persist the user's choices atomically (tmp-then-replace, the grant-store
    write discipline). Unknown keys and garbage values are dropped here too, so
    the file on disk is always in the shape the reader expects.

    An ABSENT key means "track the shipped default". Resetting a row therefore
    removes it rather than writing the current default back as a user value --
    writing it back would freeze that row, and a later change to the shipped
    default would never reach the user who had reset it."""
    clean: dict[str, Union[float, str]] = {}
    for key, raw in (overrides or {}).items():
        if key not in _ENTRIES_BY_KEY:
            continue
        value = _coerce_value(raw)
        if value is not None:
            clean[key] = value

    path = _config_path(relay_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(clean, fh, indent=2, ensure_ascii=False)
        fh.write("\n")
    tmp.replace(path)
    _STATED.clear()   # the tool descriptions say the new value from the next request on


# ---------------------------------------------------------------------------
# THE RESOLVER -- the only thing a consumer calls
# ---------------------------------------------------------------------------

def resolve_timeout(key: str, relay_dir: Optional[str] = None) -> Optional[float]:
    """The effective ceiling for ``key`` in seconds, or None for no limit.

    Resolution is two steps and no more: the user's stored value if there is one,
    otherwise the shipped default. ``relay_dir=None`` reads the live relay dir
    from shared_state.

    An unknown key resolves to None rather than raising. That direction is
    deliberate: a consumer left pointing at a retired entry should let the work
    run to completion, not take the turn down with a KeyError over a dial."""
    entry = _ENTRIES_BY_KEY.get(key)
    stored = load_timeout_overrides(_relay_dir(relay_dir)).get(key)
    if stored == NO_LIMIT:
        return None
    if isinstance(stored, (int, float)):
        return float(stored) if isinstance(stored, float) else stored
    if entry is None:
        _log.warning("resolve_timeout called with unknown key %r -- no limit applied", key)
        return None
    return entry.default_timeout_seconds


#: resolve_timeout's answers for the tool descriptions, by key (shellrecord).
_STATED: dict = {}


def stated_timeout(key: str) -> Optional[float]:
    """``resolve_timeout(key)`` for a tool DESCRIPTION: read once, then again only
    after the person saves a change in Settings (``save_timeout_overrides`` clears
    it). The tools block sits ahead of ``system`` in the prompt cache, so a per
    request read would put a fresh file read on every request for text that does
    not change. Before the app binds a relay dir nothing is kept, so an early read
    cannot pin the shipped default. A run still resolves its limit per call."""
    if key in _STATED:
        return _STATED[key]
    value = resolve_timeout(key)
    if _relay_dir(None):
        _STATED[key] = value
    return value


def effective_timeouts(relay_dir: str) -> list[dict]:
    """Every registry row with its current effective state, for the settings panel.

    Reports the value AND its provenance, because "180 seconds" alone does not
    tell the user whether that is our choice or theirs -- which is exactly what
    the reset affordance needs to know to be meaningful."""
    stored = load_timeout_overrides(relay_dir)
    rows = []
    for e in TIMEOUT_ENTRIES:
        raw = stored.get(e.key)
        is_user = e.key in stored
        no_limit = raw == NO_LIMIT
        rows.append({
            "key": e.key,
            "label": e.label,
            "help_text": e.help_text,
            "tier": e.tier,
            "seconds": None if no_limit else (raw if is_user else e.default_timeout_seconds),
            "no_limit": bool(no_limit),
            "source": "user" if is_user else "default",
            "default_seconds": e.default_timeout_seconds,
        })
    return rows
