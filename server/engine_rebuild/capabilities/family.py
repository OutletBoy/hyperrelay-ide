"""Family inheritance -- which manifest row a model id takes its axes from.

opus55bridge D7 (modelsense): a model id the manifest has no row for inherits
from its NEAREST FAMILY MEMBER, never a generic default. The rule, stated
once, is by LONGEST MATCHING ID PREFIX, measured in dash segments (ids are
normalised first, so ``claude-opus-4.8`` and ``claude-opus-4-8`` are one id):

1. An EXACT row wins.
2. The PARENT is the row whose whole id is the longest segment-prefix of the
   new id (``gpt-5`` for ``gpt-5-mini``). The parent is kept when what follows
   it carries no version number -- a variant or a dated snapshot of that model
   (``grok-4-0709``, ``claude-opus-5-5-20260601``, ``gpt-5-mini``) -- and when
   the parent is a RANGE stem (a row ending in ``-`` that itself carries a
   version, e.g. ``claude-3-``: everything under it is that range).
3. Otherwise the id is a NEW SIBLING (``claude-opus-6``): the family is every
   row sharing the longest leading run of segments with the id
   (``claude-opus``). The NEWEST member wins -- highest version numbers,
   then the later knowledge cutoff, then the shorter id -- preferring
   members with the same name words (``grok-4-2-fast-reasoning`` takes
   ``grok-4-1-fast-reasoning``, not ``grok-4-1-fast``).
   When the id continues the family's line with a NUMBER (``grok-2``,
   ``claude-opus-6``, or ends where members go on, ``gpt-4``), only members
   at or below that number count: an OLDER unknown release must never be
   credited with a later model's features. A new NAME (``claude-newfamily-1``)
   has no line to compare, so the newest member of the family wins. When no
   member qualifies, the parent (a family stem such as ``gpt-``) decides.

A version number is a segment of one to three digits, optionally led by
``v``; four or more digits is a snapshot date, never a version. Everything is
derived from the manifest's own rows -- no id list lives here, so a new row is
the whole onboarding.

WHAT A MATCH IS FOR (newmodels, the LA 2026-11-14, replacing the
modelsense-floor ruling of 2026-09-26). An EXACT row -- or a SNAPSHOT of one,
the same model under a publication date (``claude-opus-5-5-20260601``,
``grok-4-0709``, ``claude-sonnet-4-5@20250929``) -- is the model's own row
(``same_model``: the resolver's MANIFEST layer). A model with no row of its
own is ASSUMED to do what the row it continues does (``assumed_key``, the
resolver's ASSUMED layer), when that row is evidence about it:

* a VARIANT of a versioned parent (``gpt-5-nano`` of ``gpt-5``, anything
  under a versioned range stem such as ``claude-3-``) takes the parent;
* a SUCCESSOR -- the same name words with a HIGHER version than every member
  of that line (``claude-sonnet-6`` after ``claude-sonnet-5-5``,
  ``gemini-4-pro`` after ``gemini-3.1-pro``; a trailing snapshot date is
  ignored) -- takes the line's newest member.

Nothing else is assumed. An OLDER or in-between unknown release
(``claude-opus-4-9`` while ``claude-opus-5-5`` exists) is never credited
with a later model's features; a brand-new NAME (``claude-newfamily-1``) or a
variant of an unversioned catch-all row (``claude-``, ``grok``) has no line
to continue. Both get only the route's facts and the floor. PARENT and
SIBLING still name the nearest known row for grouping and for the resolver's
one-line announcement.
"""
from __future__ import annotations

import re
import threading
from dataclasses import dataclass, field
from typing import Any

from server.engine_rebuild.capabilities.manifest import (
    Manifest, match_manifest, normalize_model_id,
)

EXACT = "exact"
SNAPSHOT = "snapshot"
PARENT = "parent"
SIBLING = "sibling"

_VERSION = re.compile(r"^v?(\d{1,3})$")
_MONTHS = {
    m: i for i, m in enumerate(
        ("january", "february", "march", "april", "may", "june", "july",
         "august", "september", "october", "november", "december"), start=1)
}


@dataclass(frozen=True)
class FamilyMatch:
    """The nearest manifest row for a model id. ``relation`` is EXACT,
    SNAPSHOT, PARENT, SIBLING, or "" when nothing matched. Only a
    ``same_model`` match is the model's own row; ``assumed_key`` is the row a
    model with no row of its own is ASSUMED to match ("" = none; module
    doc)."""
    matched_key: str = ""
    axes: dict[str, Any] = field(default_factory=dict)
    relation: str = ""
    assumed_key: str = ""

    @property
    def exact(self) -> bool:
        return self.relation == EXACT

    @property
    def same_model(self) -> bool:
        """True when the row describes THIS model: an exact row, or the
        same model under a snapshot date."""
        return self.relation in (EXACT, SNAPSHOT)


@dataclass(frozen=True)
class _Row:
    key: str
    segs: tuple[str, ...]
    stem: bool
    versions: tuple[int, ...]
    cutoff: tuple[int, int]
    words: tuple[str, ...]


def _segments(normalized: str) -> tuple[str, ...]:
    # "@" is Vertex's snapshot separator (claude-sonnet-4-5@20250929)
    return tuple(s for s in normalized.replace("@", "-").split("-") if s)


def _versions(segs: tuple[str, ...]) -> tuple[int, ...]:
    out = []
    for s in segs:
        m = _VERSION.match(s)
        if m:
            out.append(int(m.group(1)))
    return tuple(out)


def _is_snapshot_date(tail: tuple[str, ...]) -> bool:
    """True when *tail* is only a publication date: one segment of four or
    more digits (``20260601``, ``0709``) or ``YYYY-MM-DD`` split into three
    segments (``2024``, ``08``, ``06``). Anything with a word or a version
    in it is a different model (``-mini``, ``-preview-0514``, ``-v2``)."""
    if len(tail) == 1:
        return tail[0].isdigit() and len(tail[0]) >= 4
    if len(tail) == 3:
        return (all(t.isdigit() for t in tail)
                and tuple(len(t) for t in tail) == (4, 2, 2))
    return False


def _words(segs: tuple[str, ...]) -> tuple[str, ...]:
    """The name without its version numbers: its shape."""
    return tuple(s for s in segs if not _VERSION.match(s))


def _cutoff(value: Any) -> tuple[int, int]:
    """'June 2026' -> (2026, 6); anything unparseable ranks oldest."""
    if not isinstance(value, str):
        return (0, 0)
    parts = value.strip().lower().split()
    if len(parts) == 2 and parts[0] in _MONTHS and parts[1].isdigit():
        return (int(parts[1]), _MONTHS[parts[0]])
    return (0, 0)


def _rows(manifest: Manifest) -> list[_Row]:
    rows = []
    for key, entry in manifest.entries.items():
        norm = normalize_model_id(key)
        segs = _segments(norm)
        if not segs:
            continue
        rows.append(_Row(
            key=key, segs=segs, stem=norm.endswith("-"),
            versions=_versions(segs),
            cutoff=_cutoff((entry or {}).get("knowledge_cutoff")),
            words=_words(segs),
        ))
    return rows


def _shared(a: tuple[str, ...], b: tuple[str, ...]) -> int:
    n = 0
    for x, y in zip(a, b):
        if x != y:
            break
        n += 1
    return n


def _pick(manifest: Manifest, row: _Row, relation: str,
          assumed: _Row | None = None) -> FamilyMatch:
    return FamilyMatch(
        matched_key=row.key,
        axes=dict((manifest.entries[row.key] or {}).get("axes", {})),
        relation=relation,
        assumed_key=assumed.key if assumed is not None else "",
    )


def _rank(r: _Row) -> tuple:
    """Newest first: highest version numbers, then the later knowledge
    cutoff, then the shorter id, then the key (stable)."""
    return (tuple(-v for v in r.versions) + (1,), (-r.cutoff[0], -r.cutoff[1]),
            len(r.segs), r.key)


def _undated(segs: tuple[str, ...]) -> tuple[str, ...]:
    """*segs* without a trailing snapshot date (one long digit run, or
    YYYY-MM-DD as three segments)."""
    for n in (1, 3):
        if len(segs) > n and _is_snapshot_date(segs[-n:]):
            return segs[:-n]
    return segs


def _successor_of(rows: list[_Row], segs: tuple[str, ...]) -> _Row | None:
    """The newest member of the line *segs* continues with a HIGHER version
    than every member, else None: an older or in-between release, or a name
    with no line, continues nothing (module doc)."""
    base = _undated(segs)
    own = _versions(base)
    if not own:
        return None
    words = _words(base)
    line = [r for r in rows
            if not r.stem and r.versions and _words(_undated(r.segs)) == words]
    if not line:
        return None
    newest = min(line, key=_rank)
    return newest if own > newest.versions else None


# match_family runs on every resolve(), and the family scan walks every row.
# Memoised per manifest OBJECT (the one in use is loaded once per process);
# the stored manifest reference guards against a recycled id(). Bounded, so a
# stream of distinct ids can never grow it without limit.
_MEMO: dict[int, tuple[Manifest, dict[str, FamilyMatch]]] = {}
_MEMO_MANIFESTS_MAX = 4
_MEMO_IDS_MAX = 2048
# The dispatch resolves on more than one thread; an eviction racing another
# must never raise (modelsense-floor attempt 3, item 6). The match itself is
# computed outside the lock.
_MEMO_LOCK = threading.Lock()


def _copy(match: FamilyMatch) -> FamilyMatch:
    """A caller's edit to ``axes`` never reaches the memo."""
    return FamilyMatch(match.matched_key, dict(match.axes), match.relation,
                       match.assumed_key)


def match_family(manifest: Manifest, model_id: str) -> FamilyMatch:
    """The manifest row *model_id* takes its axes from (see module doc)."""
    key = model_id if isinstance(model_id, str) else repr(model_id)
    with _MEMO_LOCK:
        slot = _MEMO.get(id(manifest))
        if slot is None or slot[0] is not manifest:
            while _MEMO and len(_MEMO) >= _MEMO_MANIFESTS_MAX:
                _MEMO.pop(next(iter(_MEMO)), None)
            slot = (manifest, {})
            _MEMO[id(manifest)] = slot
        known = slot[1]
        hit = known.get(key)
    if hit is None:
        hit = _match_family_uncached(manifest, model_id)
        with _MEMO_LOCK:
            while key not in known and known and len(known) >= _MEMO_IDS_MAX:
                known.pop(next(iter(known)), None)
            known[key] = hit
    return _copy(hit)


def _match_family_uncached(manifest: Manifest, model_id: str) -> FamilyMatch:
    exact = match_manifest(manifest, model_id)
    if exact.exact:
        return FamilyMatch(exact.matched_key, dict(exact.axes), EXACT)

    segs = _segments(normalize_model_id(model_id))
    if not segs:
        return FamilyMatch()
    rows = _rows(manifest)

    parents = [r for r in rows
               if len(r.segs) <= len(segs) and segs[:len(r.segs)] == r.segs]
    parent = max(parents, key=lambda r: (len(r.segs), r.stem), default=None)
    if parent is not None:
        tail = segs[len(parent.segs):]
        if not parent.stem and _is_snapshot_date(tail):
            return _pick(manifest, parent, SNAPSHOT)
        range_stem = parent.stem and bool(parent.versions)
        if range_stem or not _versions(tail):
            # a variant is assumed from a parent that is a versioned model
            return _pick(manifest, parent, PARENT,
                         parent if parent.versions else _successor_of(rows, segs))

    best = max((_shared(r.segs, segs) for r in rows), default=0)
    own = _versions(segs)
    rest = segs[best:]
    ceiling = not rest or bool(_VERSION.match(rest[0]))
    family = [r for r in rows if best and _shared(r.segs, segs) == best
              and not r.stem and (not ceiling or r.versions <= own)]
    successor = _successor_of(rows, segs)
    if not family:
        if parent:
            return _pick(manifest, parent, PARENT, successor)
        return FamilyMatch(assumed_key=successor.key) if successor else FamilyMatch()
    shaped = [r for r in family if r.words == _words(segs)]
    newest = min(shaped or family, key=_rank)
    return _pick(manifest, newest, SIBLING, successor)
