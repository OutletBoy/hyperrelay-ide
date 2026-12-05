"""Sprint 12.7 F3 -- Wording Register Audit.

Scans user-facing strings across index.html + js/components/**/*.js + js/utils/**/*.js
for first-person and second-person pronouns. Required register is formal-equal
third-person: 'the user' / 'the assistant'.

DESIGN-SPEC.md Section 25.

This test FAILS with a list of offending file:line:string triples on first run.
After F3 rewrites land, this test PASSES (zero offenders).
"""
import pytest
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

# Files in scope for the wording-register pass.
# Scoped to user-FACING strings only -- internal log messages and code comments
# are NOT in scope (they speak to developers, not the IDE user).
SCAN_TARGETS = [
    ROOT / "index.html",
    *(ROOT / "js" / "components").rglob("*.js"),
    ROOT / "js" / "utils" / "ui-utilities.js",
]

# Forbidden pronouns (case-insensitive word-boundary match).
# Pattern excludes substrings (so "yours" doesn't match "yours truly" -- the boundary
# guarantees word-level hits only).
# Second person is ALLOWED since the LA approved settingslift Revision 2
# (docs/superpowers/audits/2026-09-22/settingslift/spec.md, "Where the July
# lock gave way", item 2): the IDE speaks to the reader as "you"; it still
# never says "I" or "we".
FORBIDDEN = [
    r"\bI\b",      # capital-I only; lowercase 'i' as pronoun is rare and false-positives
    r"\bI'll\b",
    r"\bI've\b",
    r"\bI'm\b",
    r"\bI'd\b",
    r"\bme\b",
    r"\bmy\b",
    r"\bmine\b",
    r"\bwe\b",
    r"\bwe'll\b",
    r"\bwe've\b",
    r"\bwe're\b",
    r"\bwe'd\b",
    r"\bour\b",
    r"\bours\b",
    r"\bus\b",
]

# Exclusions: regex patterns whose matches are CODE, not user-facing copy.
# These represent JS identifiers / API endpoints / config keys / HTML icon tags / etc.
#
# CRITICAL: re.IGNORECASE is applied to FORBIDDEN, which causes \bI\b to match
# every lowercase 'i' (HTML <i> icon tags, JS loop counters, etc.). We pre-strip
# those code structures here so the residual matches are genuine prose-level
# first-person pronouns.
EXCLUSIONS = [
    # Comments first (so commented-out code or code samples in docs are skipped)
    r"//[^\n]*",                     # single-line comments (developer-facing)
    r"/\*[\s\S]*?\*/",               # block comments (developer-facing)
    # HTML <i> icon tags (Font Awesome / RemixIcon) -- NOT the English pronoun
    r"<i\b[^>]*>",                   # <i> or <i class="...">
    r"</i>",                         # </i>
    # JS lowercase 'i' as loop counter / index variable -- NOT English pronoun
    r"\b(?:let|const|var|for)\s+i\b",        # let i, var i, for i (declaration)
    r"\(\s*i\s*[,)\];=<>+\-*/]",             # (i,  (i)  (i=  (i<  etc -- 'i' as first arg/index
    r"\[\s*i\s*\]",                          # [i] array index
    r"\[\s*i\s*[,+\-*/]",                    # [i, [i+1 [i-1
    r"\bi\s*[=<>!+\-*/%&|^]+",               # i = i < i++ i-- i*= i+1 etc
    r"\bi\s*\.",                             # i. property access (i.x)
    r"\bi\s*\)",                             # i) (closing paren of an i-arg)
    r"\bi\s*\]",                             # i] (closing bracket)
    r"\bi\s*,",                              # i, (separator)
    r"\bi\s*;",                              # i; (statement end)
    r"\bi\s*:",                              # i: (ternary or object key)
    r"\bi\s*\?",                             # i? (ternary)
    r"&&\s*i\b|\|\|\s*i\b",                  # && i || i (boolean)
    r",\s*i\s*[)\],;.]",                     # , i)  , i.  -- 'i' as later arg
    r"=\s*i\b",                              # = i (assignment target)
    r"return\s+i\b",                         # return i
    r"<\s*i\b|>\s*i\b",                      # < i > i (comparison)
    r"\+\s*i\b|-\s*i\b|\*\s*i\b|/\s*i\b",    # + i, - i, * i, / i (math)
    r"\bi\b\s*\}",                           # i } (object value end)
    r"\bi\b(?=\s*[}\])])",                   # i followed by closing brace/bracket/paren (with optional whitespace)
    # Tailwind margin-y classes (my-1, my-2, my-3, my-4, my-N) -- common CSS utility, NOT "my" pronoun
    r"\bmy-\d+\b",                           # my-1, my-2, ... (Tailwind margin-y)
    r"\bmy-[a-z][a-z0-9-]*\b",               # my-skills, my-tab, my-cards, etc. (CSS class / data attribute)
    # Quoted single-char 'i' or "i" -- HTML tag name in createElement / querySelector
    r"['\"]i['\"]",                          # 'i' or "i"
    # CSS selector ending in element 'i' (e.g. '#btn i', '.foo i')
    r"\s+i['\"]",                            # space + i + closing quote (CSS selector)
    # Existing identifier / locale exclusions
    r"['\"]us-[a-z]+['\"]",        # locale strings like 'us-en'
    r"\.us\b",                       # property access like .us
    r"\bmy[A-Z]\w*\b",               # camelCase identifiers like myVar
    r"\bwe[A-Z]\w*\b",               # camelCase identifiers like wePayment
    r"\bI[A-Z]\w*\b",                # PascalCase like ICard, IService
    r"\.our[A-Z]\w*\b",              # .ourMethod identifiers
    r"\bourceLocation\b",            # 'source' contains 'our' -- exclude false-positive
    r"\b[a-zA-Z_$][\w$]*[Oo]ur[a-zA-Z]\w*\b",  # identifiers containing 'our' / 'Our'
    r"'me_[a-z]+'",                  # message id strings like 'me_abc'
    r'"http[s]?://[^"]+"',           # URLs
    r"'http[s]?://[^']+'",           # URLs (single-quoted)
    # A JS variable named `mine` (read-aloud, phone-shell) -- NOT the pronoun
    r"\b(?:var|let|const)\s+mine\b",
    r"\bmine\s*(?=[(?;:)&|=])",
    r"(?:[=(!&|]|\bif\s*\()\s*mine\b",
    r"['\"]en-US['\"]",              # locale string; 'US' is not the pronoun
    # The server's system-prompt mode value (server/engine_rebuild/makeup/model.py
    # PROMPT_MODES), a quoted single-token wire literal in the make-up panel -- never prose
    r"'ours'",
    r"\blogDecision\([^\n]*",        # the read-aloud decision log (developer-facing)
]

# WHITELIST -- narrative brand-voice exemption (LA-ratified 2026-05-17).
# DESIGN-SPEC §25 wording register governs UI affordance copy (buttons,
# modals, toasts, tooltips, placeholders, status text). Editorial narrative
# is a genre-distinct register; first-person authorial voice is preserved
# in the Welcome Overlay's Origin Story / Why Open Source / The Human
# Behind It / A Note on the Codebase sections.
#
# Adding new WHITELIST entries beyond the four sections above requires
# explicit LA approval. The whitelist is NOT a general-purpose escape
# hatch for awkward rewrites; if rewriting an offender produces awkward
# prose, escalate to LA in the handback rather than silently whitelisting.
#
# Whitelisted lines also cover strings sent directly to an LLM (system
# prompts, tool-result instruction messages, agent personas). The
# DESIGN-SPEC §25 wording register governs USER-FACING copy -- strings
# rendered into the IDE UI for human eyes. Model-instructional strings
# are addressed to the model and use second-person convention by design
# ("You are the assistant"); rewriting them would alter the prompt's
# behavioral effect.
#
# Each whitelisted entry below is a substring match against a single
# source-line of the offending file -- anchor uniqueness verified at
# authoring time via:
#     grep -rln "<anchor>" js/ index.html
# Each anchor must return exactly one file/line match in user-facing scope.
WHITELIST = [
    # --- LLM-prompt strings (NOT user-visible UI) ------------------------
    # ContextWheel.js -- SRE Prompt template stored as a hardcoded
    # <SYSTEM_INSTRUCTION> block sent to the model that generates checkpoint
    # manifests. Saved via /api/sre-prompts/save and used as a system prompt.
    "You are the Site Reliability Engineer (SRE)",
    "User's goal and progress",
    # tool-execution.js -- toolMessage sent to /api/external_ai/stream as the
    # next-turn instruction after a tool call. Not displayed to the user.
    "YOUR ONLY TASK: Write a brief acknowledgment",

    # --- Welcome Overlay editorial narrative (LA Path B 2026-05-17) ------
    # Origin Story para 4 -- Gemini sentient question quoted from creator's
    # actual chat with Google AI Studio. Editorial brand-voice; DESIGN-SPEC
    # §25 governs UI register only per LA call 2026-05-17.
    "How do I make an LLM more sentient",
    # Origin Story para 5 -- the Ghost/Heartbeat backstory uses first-person
    # plural to narrate the creator + AI-collaborator team voice.
    "We skipped Ghost entirely",
    # Origin Story para 6 -- the "before competitors shipped" framing is the
    # central brand-identity claim; "gave us the blueprint" preserves the
    # personal stake.
    "before our competitors shipped similar features",
    # Why Open Source? para 1 -- the "Features we'd already designed" line
    # is the trigger moment for going open source; first-person plural is
    # load-bearing.
    "Features we'd already designed",
    # Why Open Source? para 2 -- "we can get there faster than any solo
    # developer" speaks for the project + contributor community.
    "we can get there faster than any solo developer",
    # The Human Behind It para 1 -- "but we ran with it anyway, and here
    # we are" is the brand's signature defiance line.
    "but we ran with it anyway, and here we are",
    # A Note on the Codebase para 1 -- the self-deprecating monolithic
    # index.html confession depends on first-person voice for sincerity.
    "single monolithic index.html file",
]


def _strip_exclusions(text):
    """Remove ranges that match EXCLUSIONS so they don't trigger FORBIDDEN hits."""
    out = text
    for pat in EXCLUSIONS:
        out = re.sub(pat, lambda m: " " * len(m.group(0)), out)
    return out


def _find_offenders():
    offenders = []
    for path in SCAN_TARGETS:
        if not path.exists() or not path.is_file():
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        cleaned = _strip_exclusions(text)
        for forbidden_pat in FORBIDDEN:
            for m in re.finditer(forbidden_pat, cleaned, flags=re.IGNORECASE | re.MULTILINE):
                # Resolve line number from the ORIGINAL text (cleaned preserves offsets)
                line_no = text[: m.start()].count("\n") + 1
                # Pull a context window around the offender from the original text
                line_start = text.rfind("\n", 0, m.start()) + 1
                line_end = text.find("\n", m.end())
                if line_end == -1:
                    line_end = len(text)
                line_text = text[line_start:line_end].strip()

                # Apply whitelist
                if any(wl in line_text for wl in WHITELIST):
                    continue

                offenders.append((str(path.relative_to(ROOT)), line_no, line_text))
    return offenders


@pytest.mark.gate
def test_no_forbidden_pronouns_in_user_facing_strings():
    offenders = _find_offenders()
    if offenders:
        msg = "\n".join(
            f"{path}:{line}: {snippet}" for path, line, snippet in offenders
        )
        raise AssertionError(
            f"Found {len(offenders)} wording-register violations:\n{msg}\n\n"
            "The IDE speaks to the reader as 'you' (settingslift Revision 2) and\n"
            "never says 'I' or 'we'. Replacements: 'I'/'I'm' -> 'HyperRelay' or\n"
            "rephrase; 'we'/'our' -> rephrase; 'my' -> 'your'."
        )
