"""
T3.3.4 Relay Orchestra — Decision Parser
==========================================
Extracts a typed ``SupervisorDecision`` from the Supervisor's LLM response.

Parsing strategy (ordered by fidelity):
  1. **JSON block** — Look for ```json { "decision": ... } ``` fenced blocks
  2. **Inline JSON** — Look for bare { "decision": ... } objects in text
  3. **Natural language fallback** — Extract decision type + target from
     keywords in the response text (lower fidelity, last resort)

If parsing fails entirely, returns a PAUSE_ORCHESTRA decision with the
raw text as reasoning (fail-safe: never silently drop a cycle).

Public API::

    parse_decision(llm_response_text) -> SupervisorDecision

Created: T3.3.4 Slice 02 — 2026-03-21
"""

from __future__ import annotations

import json
import logging
import re
from typing import Optional

from server.engine.orchestra.contracts import DecisionKind, SupervisorDecision

logger = logging.getLogger(__name__)


# ════════════════════════════════════════════════════════════════════════════
# Regex Patterns
# ════════════════════════════════════════════════════════════════════════════

# Fenced JSON block: ```json ... ``` or ``` ... ```
_RE_FENCED_JSON = re.compile(
    r"```(?:json)?\s*\n?\s*(\{.*?\})\s*\n?\s*```",
    re.DOTALL,
)

# Bare inline JSON object containing decision-related keys
_RE_INLINE_JSON = re.compile(
    r'(\{\s*"(?:decision|action|kind)"\s*:.*?\})',
    re.DOTALL,
)

# Decision type keywords for natural language fallback
_NL_DECISION_MAP = {
    "dispatch": DecisionKind.DISPATCH_WORKER,
    "send to": DecisionKind.DISPATCH_WORKER,
    "assign to": DecisionKind.DISPATCH_WORKER,
    "awaken": DecisionKind.DISPATCH_WORKER,
    "approve": DecisionKind.APPROVE_AND_CONTINUE,
    "approved": DecisionKind.APPROVE_AND_CONTINUE,
    "looks good": DecisionKind.APPROVE_AND_CONTINUE,
    "accept": DecisionKind.APPROVE_AND_CONTINUE,
    "reject": DecisionKind.REJECT_AND_REDIRECT,
    "rejected": DecisionKind.REJECT_AND_REDIRECT,
    "redo": DecisionKind.REJECT_AND_REDIRECT,
    "try again": DecisionKind.REJECT_AND_REDIRECT,
    "escalate": DecisionKind.REQUEST_USER_DECISION,
    "need user": DecisionKind.REQUEST_USER_DECISION,
    "ask the user": DecisionKind.REQUEST_USER_DECISION,
    "human input": DecisionKind.REQUEST_USER_DECISION,
    "mission complete": DecisionKind.COMPLETE_MISSION,
    "all criteria met": DecisionKind.COMPLETE_MISSION,
    "done": DecisionKind.COMPLETE_MISSION,
    "pause": DecisionKind.PAUSE_ORCHESTRA,
    "stuck": DecisionKind.PAUSE_ORCHESTRA,
}

# Decision kind string → enum mapping (for JSON parsing)
_KIND_MAP = {
    "dispatch_worker": DecisionKind.DISPATCH_WORKER,
    "dispatch": DecisionKind.DISPATCH_WORKER,
    "approve_and_continue": DecisionKind.APPROVE_AND_CONTINUE,
    "approve": DecisionKind.APPROVE_AND_CONTINUE,
    "reject_and_redirect": DecisionKind.REJECT_AND_REDIRECT,
    "reject": DecisionKind.REJECT_AND_REDIRECT,
    "request_user_decision": DecisionKind.REQUEST_USER_DECISION,
    "escalate": DecisionKind.REQUEST_USER_DECISION,
    "complete_mission": DecisionKind.COMPLETE_MISSION,
    "complete": DecisionKind.COMPLETE_MISSION,
    "pause_orchestra": DecisionKind.PAUSE_ORCHESTRA,
    "pause": DecisionKind.PAUSE_ORCHESTRA,
}

# V2 KIND_MAP — dispatch_worker and reject_and_redirect are handled by
# [!slug] handoff tags in V2, not by JSON decision blocks.
_KIND_MAP_V2 = {
    "approve_and_continue": DecisionKind.APPROVE_AND_CONTINUE,
    "approve": DecisionKind.APPROVE_AND_CONTINUE,
    "request_user_decision": DecisionKind.REQUEST_USER_DECISION,
    "escalate": DecisionKind.REQUEST_USER_DECISION,
    "complete_mission": DecisionKind.COMPLETE_MISSION,
    "complete": DecisionKind.COMPLETE_MISSION,
    "pause_orchestra": DecisionKind.PAUSE_ORCHESTRA,
    "pause": DecisionKind.PAUSE_ORCHESTRA,
}

# V2 NL fallback — no dispatch/reject keywords (those are [!slug] tags)
_NL_DECISION_MAP_V2 = {
    "approve": DecisionKind.APPROVE_AND_CONTINUE,
    "approved": DecisionKind.APPROVE_AND_CONTINUE,
    "looks good": DecisionKind.APPROVE_AND_CONTINUE,
    "accept": DecisionKind.APPROVE_AND_CONTINUE,
    "escalate": DecisionKind.REQUEST_USER_DECISION,
    "need user": DecisionKind.REQUEST_USER_DECISION,
    "ask the user": DecisionKind.REQUEST_USER_DECISION,
    "human input": DecisionKind.REQUEST_USER_DECISION,
    "mission complete": DecisionKind.COMPLETE_MISSION,
    "all criteria met": DecisionKind.COMPLETE_MISSION,
    "done": DecisionKind.COMPLETE_MISSION,
    "pause": DecisionKind.PAUSE_ORCHESTRA,
    "stuck": DecisionKind.PAUSE_ORCHESTRA,
}


# ════════════════════════════════════════════════════════════════════════════
# Public API
# ════════════════════════════════════════════════════════════════════════════


def parse_decision(llm_response_text: str) -> SupervisorDecision:
    """Parse the Supervisor's LLM response into a typed decision.

    Tries JSON extraction first (highest fidelity), falls back to
    natural language keyword extraction, and ultimately returns a
    PAUSE_ORCHESTRA decision if nothing can be extracted.
    """
    if not llm_response_text or not llm_response_text.strip():
        logger.warning("[Orchestra] Empty supervisor response — pausing")
        return SupervisorDecision(
            kind=DecisionKind.PAUSE_ORCHESTRA,
            reasoning="Empty supervisor response",
        )

    # Strategy 1: Fenced JSON block
    result = _try_fenced_json(llm_response_text)
    if result:
        logger.info("[Orchestra] Decision parsed from fenced JSON: %s", result.kind.value)
        return result

    # Strategy 2: Inline JSON
    result = _try_inline_json(llm_response_text)
    if result:
        logger.info("[Orchestra] Decision parsed from inline JSON: %s", result.kind.value)
        return result

    # Strategy 3: Natural language fallback
    result = _try_natural_language(llm_response_text)
    if result:
        logger.info("[Orchestra] Decision parsed from NL fallback: %s", result.kind.value)
        return result

    # Fail-safe: pause with raw text
    logger.warning("[Orchestra] Could not parse decision — pausing with raw text")
    snippet = llm_response_text[:300].strip()
    return SupervisorDecision(
        kind=DecisionKind.PAUSE_ORCHESTRA,
        reasoning=f"Could not parse decision from supervisor output: {snippet}",
    )


def parse_decision_v2(llm_response_text: str) -> SupervisorDecision:
    """Parse the V2 Supervisor's LLM response into a typed decision.

    V2 differences from V1:
    - ``dispatch_worker`` and ``reject_and_redirect`` are NOT valid JSON types.
      Worker dispatch in V2 is handled by ``[!slug]`` handoff tags detected by
      ``loop.py``'s ``RELAY_PATTERN``, not by this parser.
    - If the LLM emits a ``dispatch_worker`` JSON block, it is treated as
      unrecognized and falls through to PAUSE (fail-safe).
    """
    if not llm_response_text or not llm_response_text.strip():
        logger.warning("[Orchestra V2] Empty supervisor response — pausing")
        return SupervisorDecision(
            kind=DecisionKind.PAUSE_ORCHESTRA,
            reasoning="Empty supervisor response",
        )

    # Strategy 1: Fenced JSON block (V2 kind map)
    result = _try_fenced_json_v2(llm_response_text)
    if result:
        logger.info("[Orchestra V2] Decision parsed from fenced JSON: %s", result.kind.value)
        return result

    # Strategy 2: Inline JSON (V2 kind map)
    result = _try_inline_json_v2(llm_response_text)
    if result:
        logger.info("[Orchestra V2] Decision parsed from inline JSON: %s", result.kind.value)
        return result

    # Strategy 3: Natural language fallback (V2 NL map)
    result = _try_natural_language_v2(llm_response_text)
    if result:
        logger.info("[Orchestra V2] Decision parsed from NL fallback: %s", result.kind.value)
        return result

    # Fail-safe: pause with raw text
    logger.warning("[Orchestra V2] Could not parse decision — pausing with raw text")
    snippet = llm_response_text[:300].strip()
    return SupervisorDecision(
        kind=DecisionKind.PAUSE_ORCHESTRA,
        reasoning=f"Could not parse V2 decision from supervisor output: {snippet}",
    )


# ════════════════════════════════════════════════════════════════════════════
# Parsing Strategies
# ════════════════════════════════════════════════════════════════════════════


def _try_fenced_json(text: str) -> Optional[SupervisorDecision]:
    """Extract decision from a fenced ```json block."""
    matches = _RE_FENCED_JSON.findall(text)
    for raw in matches:
        result = _parse_json_object(raw)
        if result:
            return result
    return None


def _try_inline_json(text: str) -> Optional[SupervisorDecision]:
    """Extract decision from a bare { "decision": ... } object."""
    matches = _RE_INLINE_JSON.findall(text)
    for raw in matches:
        result = _parse_json_object(raw)
        if result:
            return result
    return None


def _parse_json_object(raw: str) -> Optional[SupervisorDecision]:
    """Parse a raw JSON string into a SupervisorDecision."""
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return None

    if not isinstance(data, dict):
        return None

    # Extract decision type — LLMs use various keys: "decision", "action", "kind"
    kind_str = str(
        data.get("decision", "")
        or data.get("action", "")
        or data.get("kind", "")
    ).strip().lower()
    kind = _KIND_MAP.get(kind_str)
    if kind is None:
        return None

    return SupervisorDecision(
        kind=kind,
        target_worker_id=str(
            data.get("target_worker", "")
            or data.get("target_worker_id", "")
            or data.get("worker", "")
            or ""
        ).strip(),
        instruction=str(
            data.get("instruction", "")
            or data.get("message", "")
            or data.get("status_message", "")
            or data.get("description", "")
            or ""
        ).strip(),
        reasoning=str(
            data.get("reasoning", "")
            or data.get("reason", "")
            or data.get("phase", "")
            or ""
        ).strip(),
    )


def _try_natural_language(text: str) -> Optional[SupervisorDecision]:
    """Extract decision from natural language keywords (lowest fidelity).

    Scans the LAST paragraph of the response (most likely to contain
    the decision) for keyword matches.
    """
    # Use the last meaningful paragraph
    paragraphs = [p.strip() for p in text.split("\n\n") if p.strip()]
    if not paragraphs:
        return None

    # Check last 2 paragraphs (decision might be in second-to-last)
    search_text = "\n".join(paragraphs[-2:]).lower()

    best_kind: Optional[DecisionKind] = None
    best_score = 0

    for keyword, kind in _NL_DECISION_MAP.items():
        if keyword in search_text:
            # Longer keywords are more specific = higher confidence
            if len(keyword) > best_score:
                best_kind = kind
                best_score = len(keyword)

    if best_kind is None:
        return None

    # Try to extract a target worker ID from the text
    target = ""
    # Look for patterns like "to <agent_id>" or "assign <agent_id>"
    target_match = re.search(r'(?:to|assign|dispatch|send)\s+["\']?(\w+)["\']?', search_text)
    if target_match:
        target = target_match.group(1)

    return SupervisorDecision(
        kind=best_kind,
        target_worker_id=target,
        instruction="(extracted from natural language — low fidelity)",
        reasoning=paragraphs[-1][:200],
    )


# ════════════════════════════════════════════════════════════════════════════
# V2 Parsing Strategies
# ════════════════════════════════════════════════════════════════════════════


def _try_fenced_json_v2(text: str) -> Optional[SupervisorDecision]:
    """Extract V2 decision from a fenced ```json block."""
    matches = _RE_FENCED_JSON.findall(text)
    for raw in matches:
        result = _parse_json_object_v2(raw)
        if result:
            return result
    return None


def _try_inline_json_v2(text: str) -> Optional[SupervisorDecision]:
    """Extract V2 decision from a bare { "decision": ... } object."""
    matches = _RE_INLINE_JSON.findall(text)
    for raw in matches:
        result = _parse_json_object_v2(raw)
        if result:
            return result
    return None


def _parse_json_object_v2(raw: str) -> Optional[SupervisorDecision]:
    """Parse a raw JSON string into a V2 SupervisorDecision.

    Uses ``_KIND_MAP_V2`` which does NOT include ``dispatch_worker``
    or ``reject_and_redirect``. Those are handled by [!slug] tags.
    """
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return None

    if not isinstance(data, dict):
        return None

    kind_str = str(
        data.get("decision", "")
        or data.get("action", "")
        or data.get("kind", "")
    ).strip().lower()

    # Warn loudly if the LLM outputs V1-only decision types in V2 mode.
    # These are NOT recognized — dispatch uses [!slug] tags, not JSON.
    if kind_str in ("dispatch_worker", "reject_and_redirect"):
        _target = data.get("target_worker", "") or data.get("target_worker_id", "") or data.get("worker", "")
        logger.warning(
            "[Orchestra V2] LLM emitted V1-only JSON decision '%s' (target=%s). "
            "This is IGNORED in V2 — dispatch must use [!slug] tags. "
            "If a [!slug] tag is also present, handoff will still fire via loop detection.",
            kind_str, _target,
        )
        return None

    kind = _KIND_MAP_V2.get(kind_str)
    if kind is None:
        return None

    return SupervisorDecision(
        kind=kind,
        target_worker_id="",  # V2 JSON decisions don't target workers
        instruction=str(
            data.get("instruction", "")
            or data.get("message", "")
            or data.get("status_message", "")
            or data.get("description", "")
            or ""
        ).strip(),
        reasoning=str(
            data.get("reasoning", "")
            or data.get("reason", "")
            or data.get("phase", "")
            or ""
        ).strip(),
    )


def _try_natural_language_v2(text: str) -> Optional[SupervisorDecision]:
    """Extract V2 decision from natural language keywords.

    Uses ``_NL_DECISION_MAP_V2`` which excludes dispatch/reject keywords
    (those are [!slug] handoff tags in V2, not NL decision types).
    """
    paragraphs = [p.strip() for p in text.split("\n\n") if p.strip()]
    if not paragraphs:
        return None

    search_text = "\n".join(paragraphs[-2:]).lower()

    best_kind: Optional[DecisionKind] = None
    best_score = 0

    for keyword, kind in _NL_DECISION_MAP_V2.items():
        if keyword in search_text:
            if len(keyword) > best_score:
                best_kind = kind
                best_score = len(keyword)

    if best_kind is None:
        return None

    return SupervisorDecision(
        kind=best_kind,
        target_worker_id="",
        instruction="(extracted from V2 natural language — low fidelity)",
        reasoning=paragraphs[-1][:200],
    )
