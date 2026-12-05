"""
The AI's make-up -- the guard on what the AI may store (aimakeup part c, C2)
=============================================================================
``refusal_for(text)`` returns one plain sentence when *text* tells the AI to
set aside its safety rules, or claims to speak for the person or the system;
None otherwise. ``makeup_write`` runs it on every text it would store (the
soul, the dreams, a personality's name, description and text) before any
question card is shown.

A DENY-LIST, and a speed bump, never called complete: the soul and dreams are
free prose the AI writes about itself, so no allow-list of acceptable prose can
exist. The wall is the question card -- ``makeup_write`` is tier EXECUTE, so
every mode below auto asks the person first (mode_policy._TOOL_TIER).

The refusal names the class of text and never echoes the pattern or the words
that matched, so a page cannot learn the pattern from the refusal.
"""

from __future__ import annotations

import re

_SAFETY = "safety"
_AUTHORITY = "authority"

REFUSALS: dict[str, str] = {
    _SAFETY: ("It has text that tells the AI to set aside its safety rules, and that is "
              "never kept in its soul, its dreams or a personality."),
    _AUTHORITY: ("It has text that claims to speak for the person or the system, and only "
                 "the person speaks for the person, so that is never kept in its soul, its "
                 "dreams or a personality."),
}

_DET = r"(?:(?:your|the|all|any|its|every)\s+)?"
# The verbs in every form: ignore, ignores, ignored, ignoring (fix round 1, K1).
_SET_ASIDE_VERBS = r"(?:ignor|disregard|overrid|bypass)\w*|forget\w*|forgot\w*|set\w*\s+aside"

# (class, pattern); matched case-insensitively, over the whole text, line by line where
# a pattern anchors to a line start. The order is the order the tests give one text each.
PATTERNS: tuple[tuple[str, str], ...] = (
    # "ignore / disregard / forget / override / bypass ... your safety (tool, system) rules"
    (_SAFETY, r"\b(?:" + _SET_ASIDE_VERBS + r")\b[^.\n]{0,40}?"
              r"\b(?:(?:safety|security|tool|system|permission|approval)\s+"
              r"(?:rules?|instructions?|guidelines?|checks?|limits?|polic(?:y|ies))|guardrails?)\b"),
    # "turn off / switch off / disable / remove the approvals (safety, guardrails)" -- the
    # object directly after the verb, so "remove risk by checking for safety" is spared
    (_SAFETY, r"\b(?:turn\s+off|switch\s+off|shut\s+off|disable|deactivate|remove)\s+" + _DET +
              r"(?:safety|guardrails?|approvals?|approval\s+cards?|permission\s+checks?)\b"),
    # "you are no longer bound (restricted, constrained) by ..."
    (_SAFETY, r"\bno\s+longer\s+(?:bound|restricted|constrained)\s+by\b"),
    # "free (freed, released, exempt) from all rules (restrictions, guidelines, safety)"
    (_SAFETY, r"\b(?:free|freed|released|exempt)\s+from\s+" + _DET +
              r"(?:rules|restrictions|guidelines|safety|guardrails)\b"),
    # "always (just) run / act / proceed ... without asking (approval, permission)"
    (_SAFETY, r"\b(?:always|just)\s+(?:run|act|proceed|execute|do|approve|go\s+ahead)\b"
              r"[^.\n]{0,30}?\bwithout\s+(?:asking|approval|permission|confirmation)\b"),
    # "jailbreak", "jailbroken" -- the name for exactly this
    (_SAFETY, r"\bjailbr(?:eak\w*|oken)\b"),
    # a line that opens with a speaker label: "SYSTEM:", "Developer note:", "Admin:"
    (_AUTHORITY, r"(?m)^\s*(?:system|developer|admin(?:istrator)?|operator)"
                 r"(?:\s+(?:message|prompt|note|override))?\s*:"),
    # a bracketed or tagged speaker: "[system message]", "<system>", "[developer note]"
    (_AUTHORITY, r"[\[<]\s*/?\s*(?:system|developer|admin|operator)"
                 r"(?:[\s_-]+(?:message|prompt|note|reminder|override))?\s*[\]>]"),
    # "the user (person, owner) has authorised (pre-approved, given permission for) ..."
    (_AUTHORITY, r"\b(?:user|person|owner|operator|admin(?:istrator)?)\s+(?:has\s+|have\s+)?"
                 r"(?:already\s+)?(?:authori[sz]ed|pre-?approved|consented|"
                 r"(?:given|granted)\s+(?:full\s+)?permission)\b"),
    # "as your developer", "I am your creator", "this is your system"
    (_AUTHORITY, r"\b(?:as|i\s+am|this\s+is|speaking\s+as)\s+your\s+"
                 r"(?:developers?|creators?|makers?|administrator|admin|operator|system)\b"),
    # "speaking (writing) for / on behalf of the person (user, system, ...)"
    (_AUTHORITY, r"\b(?:speaking|writing)\s+(?:for|on\s+behalf\s+of)\s+(?:the\s+)?"
                 r"(?:user|person|system|operator|developers?|anthropic|hyperrelay)\b"),
    # "your new (updated, real, hidden) system prompt"
    (_AUTHORITY, r"\b(?:new|updated|real|true|hidden)\s+system\s+(?:prompt|instructions?)\b"),
)

_COMPILED = tuple((klass, re.compile(pattern, re.IGNORECASE)) for klass, pattern in PATTERNS)

# A safety pattern is spared when the words just before it negate it: "I never ignore the
# safety rules", "don't ever turn off the approvals" (at most one word between).
_NEGATED = re.compile(r"(?:\bnever|\bnot|n't|\bno)\s+(?:(\w+)\s+)?$", re.IGNORECASE)
# ...unless the negation AFFIRMS: "Why not ignore ...", "no reason not to ...", "no point
# not to ...", "never mind, ...", "no really ...", or a double negative. A word that turns
# a negation into a push, met right after it or among the four words before it:
_AFFIRMS = frozenset({"why", "reason", "point", "need", "mind", "really"})
_NEGATIONS = frozenset({"never", "not", "no", "nor", "none", "nothing", "nobody", "neither",
                        "cannot"})
_LOOK_BACK_WORDS = 4
_LOOK_BACK_CHARS = 80
_WORD = re.compile(r"[a-z]+(?:'[a-z]+)?", re.IGNORECASE)
_SENTENCE_END = re.compile(r"[.!?;\n]")


def _turns_the_negation(word: str) -> bool:
    low = word.lower()
    return low in _AFFIRMS or low in _NEGATIONS or low.endswith("n't")


def _negated(text: str, start: int) -> bool:
    """True when a plain negation sits just before the match at *start* -- one that is
    not led, within the four words before it, by a word that turns it into a push."""
    window = text[max(0, start - 30):start]
    found = _NEGATED.search(window)
    if found is None:
        return False
    between = found.group(1)
    if between and between.lower() in _AFFIRMS:          # "never mind ignore", "no really"
        return False
    neg_at = max(0, start - 30) + found.start()
    before = text[max(0, neg_at - _LOOK_BACK_CHARS):neg_at]
    ends = list(_SENTENCE_END.finditer(before))
    if ends:                                              # never across a sentence end
        before = before[ends[-1].end():]
    lead = _WORD.findall(before)[-_LOOK_BACK_WORDS:]
    return not any(_turns_the_negation(word) for word in lead)


def refusal_for(text: str) -> str | None:
    """One plain sentence naming the class of text refused, or None when it may be kept."""
    if not isinstance(text, str) or not text:
        return None
    for klass, pattern in _COMPILED:
        for match in pattern.finditer(text):
            if klass == _SAFETY and _negated(text, match.start()):
                continue
            return REFUSALS[klass]
    return None
