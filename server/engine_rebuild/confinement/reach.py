"""reach.py -- the reach axis's pure verdict layer (spec sec.6.1-6.3; T1 family
doc sec.4 = the gate compose order this feeds) plus the INTERIM user-pointed-path
matcher (spec sec.6.2).

``location_verdict`` governs WRITE / DELETE / EXECUTE effects only -- READs are
free here regardless of the reach axis (the e2-s3 read-confinement knob is a
SEPARATE, separately-toggled gate at the file-tool validation site, not a widening
of this module's effect-class set) --
free everywhere except secret paths (ADR-057's read-liberal constraint; the
secret check is a separate gate step, not this module's concern). An action
passes reach when its effect targets are inside the workspace root, OR
explicitly granted (``GrantStore.is_granted``), OR inside a path the user
pointed at this turn. Any single failing WRITE/DELETE/EXECUTE effect cards the
whole set -- worst wins, no partial-pass.

``pointed_paths`` is the T1 INTERIM matcher (spec sec.6.2, Helper note 1,
binding): a path counts as user-pointed ONLY when it appears in the USER's own
message text this turn (typed or @-mentioned) -- callers supply that raw text
as an argument; threading it from the live engine construction site is T1-c's
job, deliberately out of this pure module's scope. The matcher is DELIBERATELY
NARROW: ambiguity resolves to NOT-pointed (falls through to a reach card --
one card, never a hole). False negatives cost one extra card; false positives
would silently widen the jail, which is the asymmetry this module is built
around. **Retirement note (T3):** this textual match is an interim stand-in
for true origin-tag provenance on the content-part ledger; T3 replaces it in
place and this function is removed then.
"""
from __future__ import annotations

import re
from pathlib import Path

from server.engine_rebuild.confinement.effects import _canon
from server.engine_rebuild.confinement.path_spelling import plain_spelling

_WRITEISH_CLASSES = frozenset({"WRITE", "DELETE", "EXECUTE"})


def is_under(child: str, ancestor: str) -> bool:
    """True if `child` is exactly `ancestor` or nested under it.

    Pure string-prefix compare on ``Path.parts`` -- no filesystem I/O, no
    resolution. Callers pass already-canonical paths. ONE definition, shared
    by this module and grant_store.py so containment can never drift between
    the two. Both sides are read in their plain spelling first (pathfloors item
    10); a device path with no plain spelling is under nothing.
    """
    child_plain, ancestor_plain = plain_spelling(str(child)), plain_spelling(str(ancestor))
    if child_plain is None or ancestor_plain is None:
        return False
    c = Path(child_plain).parts
    a = Path(ancestor_plain).parts
    return len(c) >= len(a) and c[: len(a)] == a


def first_carding_path(effect_set, grants, session_id, *, workspace_root, pointed,
                       write_block: bool = False):
    """The first WRITE/DELETE/EXECUTE effect path that cards the set, or None if
    the set passes reach. This is the GRANT TARGET the accept-branch consumes
    (T1-e1 T3) -- the reach card needs to name which path a scope grant applies
    to. Callers that only need the verdict use ``location_verdict`` (below).

    ``write_block`` (e2-s3) is the posture knob: under it, an out-of-workspace
    writeish target offends REGARDLESS of grant or pointing, and the caller turns
    the returned path into a BLOCK rather than a card. Both rescue arms are skipped
    on purpose -- Lockdown's contract is "no out-of-workspace writes", which is
    strictly stronger than any grant, and the design says the block ships with no
    grant buttons. Neither the grant nor the pointing is consumed or deleted, so
    turning the knob off restores exactly the prior behaviour.

    NOT called on the resolution_incomplete branch (that cards the whole set with
    no single offending path -- gate.py handles that case ahead of this)."""
    for effect in effect_set.effects:
        if effect.effect_class not in _WRITEISH_CLASSES:
            continue
        path = effect.path
        if is_under(path, workspace_root):
            continue
        if write_block:
            return path
        if grants.is_granted(path, session_id):
            continue
        if any(is_under(path, p) for p in pointed):
            continue
        return path
    return None


def location_verdict(effect_set, grants, session_id, *, workspace_root, pointed,
                     write_block: bool = False) -> str:
    """"pass" | "card" | "block" -- axis 2 (reach) only; callers compose this with
    the secrets/egress/action-class checks per the family doc sec.4 gate order.

    "block" appears only under the e2-s3 ``write_block`` posture knob, and only for
    the same WRITE/DELETE/EXECUTE-outside-the-workspace situation that would
    otherwise card: the knob narrows the carded lane to a blocked lane and widens
    nothing (rider 1, subtract-only). An incomplete resolution keeps its ADR-056
    fail-safe card unchanged -- it is already un-promotable, and reclassifying it
    here would move a floor verdict on a knob's account."""
    if effect_set.resolution_incomplete:
        return "card"
    offending = first_carding_path(
        effect_set, grants, session_id,
        workspace_root=workspace_root, pointed=pointed, write_block=write_block,
    )
    if offending is None:
        return "pass"
    return "block" if write_block else "card"


# --- pointed_paths: T1 interim user-pointed-path matcher (spec 6.2) --------

_AT_MENTION = re.compile(r"@(\S+)")
_QUOTED = re.compile(r'"([^"]*)"|\'([^\']*)\'')
_PURE_NUMERIC_FRACTION_OR_DATE = re.compile(r"^\d+[/\\]\d+$")
_DRIVE_PREFIX = re.compile(r"^[A-Za-z]:[/\\]")
# Punctuation stripped from bare tokens, SPLIT BY SIDE. The dot appears in the
# TRAILING set only: a trailing period ends a sentence, but a LEADING dot is the
# relative-path marker itself. Stripping it from the front turned a
# workspace-relative token into a root-anchored one ("check ../ for the config"
# minted the filesystem root, which seed_pointed_grants then granted at session
# scope -- authorization WIDENED by ordinary typing). Openers have no trailing
# form and closers no leading form, so each sits on exactly one side.
_LEADING_STRIP = "([{"
_TRAILING_STRIP = ".,;:!?)]}"
# A token built only from dots and separators ("." "./" "../" "..\" "../../")
# states a DIRECTION, not a target. Per the module docstring's asymmetry,
# ambiguity resolves to NOT-pointed: the cost is one extra reach card, whereas
# admitting it silently grants the workspace parent (or higher) for the session.
_NO_NAMED_TARGET = re.compile(r"^[.\\/]+$")


def _is_filesystem_root(canon: str) -> bool:
    """True when a canonical path is a volume/filesystem root (``C:\\``, ``/``).

    Belt-and-braces companion to the split strip: a root is never a meaningful
    pointed target, and a root grant covers every path on the volume, so it is
    dropped no matter which extraction source produced it."""
    p = Path(canon)
    return p.parent == p


def _looks_like_path_shape(token: str) -> bool:
    if not token:
        return False
    # Reject pure-numeric fraction/date shapes FIRST (3/4, 07/18) -- ambiguity
    # resolves to NOT-pointed, never a guess (module docstring asymmetry).
    if _PURE_NUMERIC_FRACTION_OR_DATE.match(token):
        return False
    if _NO_NAMED_TARGET.match(token):
        return False
    if token.startswith("~"):
        return True
    if _DRIVE_PREFIX.match(token):
        return True
    return "/" in token or "\\" in token


def pointed_paths(user_text: str, working_dir: str) -> frozenset[str]:
    """Extract path-shaped candidates from the user's OWN turn text and
    canonicalize each via `effects._canon` (imported, never duplicated).
    Extraction sources: (a) @-prefixed tokens, (b) double/single-quoted spans,
    (c) bare tokens matching a path shape. Failures to canonicalize are
    dropped silently. Returns a frozenset of canonical absolute paths."""
    if not user_text:
        return frozenset()

    candidates: list[str] = []
    consumed_spans: list[tuple[int, int]] = []

    for m in _AT_MENTION.finditer(user_text):
        candidates.append(m.group(1))
        consumed_spans.append(m.span())

    for m in _QUOTED.finditer(user_text):
        inner = m.group(1) if m.group(1) is not None else m.group(2)
        if inner:
            candidates.append(inner)
        consumed_spans.append(m.span())

    # Blank out already-consumed spans so bare-token scanning doesn't
    # re-process the same substring (keeps output narrow, not noisy).
    remaining = user_text
    for start, end in sorted(consumed_spans, reverse=True):
        remaining = remaining[:start] + " " + remaining[end:]
    for tok in remaining.split():
        candidates.append(tok.lstrip(_LEADING_STRIP).rstrip(_TRAILING_STRIP))

    out: set[str] = set()
    for raw in candidates:
        candidate = raw.strip()
        if not candidate or not _looks_like_path_shape(candidate):
            continue
        canon, _err = _canon(candidate, working_dir)
        if canon is None or _is_filesystem_root(canon):
            continue
        out.add(canon)
    return frozenset(out)
