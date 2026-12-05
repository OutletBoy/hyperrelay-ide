"""GrantStore -- the reach axis's persistence layer (spec sec.6.5; T1 family doc
sec.3 = the LOCKED contract T1-c/T1-e consume verbatim).

Three grant scopes, one lock:
  * ``once``    -- single-shot, in-memory, consumed by the next ``is_granted``
                   hit for the exact path.
  * ``session`` -- in-memory, dies with the process.
  * ``project`` -- persisted to ONE human-readable JSON file (path supplied by
                   the caller -- this module does not locate it; that lookup
                   is T1-c's wiring concern per the family decomposition).

Concurrency (spec 13-6, BINDING): every method is thread-safe under a single
``threading.Lock``. ``is_granted`` reads a consistent snapshot -- no torn reads
under parallel tool calls.

Fail-safe (spec 6.5): an unreadable/corrupt project file is treated as EMPTY
(the jail shrinks to its seed + live session grants) -- this module never
raises out of ``is_granted`` and never fails open.
"""
from __future__ import annotations

import datetime
import json
import logging
import threading
from pathlib import Path

from server.engine_rebuild.confinement.reach import is_under

logger = logging.getLogger(__name__)

_VALID_SCOPES = frozenset({"once", "session", "project"})

# Bound the in-memory session/once maps (T1-e1 T6, rider 6): each grows one KEY
# per session_id for the life of the process with no natural eviction. Cap the
# distinct-session count and drop the OLDEST-inserted session FIFO on overflow --
# the audit-log/shadow-sweep retention pattern. The cap is far above any realistic
# single-user concurrent-session count, so eviction only ever reclaims long-dead
# sessions; project grants (persisted) are unaffected.
_MAX_SESSIONS = 256


class GrantStore:
    """Concurrency-safe grant store for the reach jail (once/session/project)."""

    def __init__(self, project_file: Path, *, max_sessions: int = _MAX_SESSIONS) -> None:
        self._project_file = Path(project_file)
        self._lock = threading.Lock()
        # session_id -> {canonical_path: origin} (T1-e1-R2: origin is the grant's
        # PROVENANCE -- "user_pointed" | "scope_button"). once stays a plain set:
        # a once grant is only ever a scope-button click (there is no pointed once).
        self._session: dict[str, dict[str, str]] = {}
        self._once: dict[str, set[str]] = {}
        self._max_sessions = max_sessions

    def _evict_over_cap_locked(self) -> None:
        """Drop the least-recently-used sessions until each in-memory map is
        within the cap. Caller holds ``self._lock``. dict preserves insertion
        order and ``_touch_locked`` moves an active key to the END on every
        grant/hit, so ``next(iter(m))`` is the LEAST-recently-used key (T1-e1-R1
        F4: was pure FIFO-by-insertion, which evicted the longest-lived/often-
        CURRENT session first regardless of liveness)."""
        for m in (self._session, self._once):
            while len(m) > self._max_sessions:
                del m[next(iter(m))]

    @staticmethod
    def _touch_locked(m: dict, key: str) -> None:
        """Move ``key`` to the end of ``m``'s insertion order (LRU-touch, F4).
        Caller holds ``self._lock``. No-op if the key is absent."""
        if key in m:
            m[key] = m.pop(key)

    # -- public API (family doc sec.3, frozen) --------------------------------

    def grant(
        self, canonical_path: str, session_id: str, scope: str,
        *, origin: str = "scope_button",
    ) -> None:
        """Record a grant. ``origin`` (T1-e1-R2) is the PROVENANCE of a SESSION
        grant: "user_pointed" (the path was named in the user's own turn text and
        seeded by permission_engine.seed_pointed_grants -- "pointing IS the grant")
        or "scope_button" (the user clicked a remember-scope button on an approval
        card). It is the only signal distinguishing the two AT LISTING TIME, since
        a pointed grant never routes through the scope-button accept path (so its
        audit grant_applied stays null). once/project grants are always
        scope-button-originated, so origin is tracked only in the session map.
        Precedence on re-grant (T1-e1 smoke finding, NOT last-write-wins): a later
        scope-button click re-marks a previously-pointed path (the stronger,
        deliberate act), but a later text mention NEVER downgrades an explicit
        scope-button origin (seed_pointed_grants re-seeds on every turn)."""
        if scope not in _VALID_SCOPES:
            raise ValueError(f"invalid grant scope: {scope!r} (must be one of {sorted(_VALID_SCOPES)})")
        if origin == "user_pointed" and scope != "session":
            # The once/project maps have nowhere to store an origin, and the
            # permission engine's granted-location fallback labels a consumed
            # once-grant "you allowed earlier" ON THE STRENGTH of this rejection:
            # accepting the combination here would silently drop the provenance
            # and let a consent surface assert a button click that never happened.
            raise ValueError(
                f"origin 'user_pointed' is only valid on session scope, got {scope!r}"
            )
        with self._lock:
            if scope == "once":
                self._once.setdefault(session_id, set()).add(canonical_path)
                self._touch_locked(self._once, session_id)
                self._evict_over_cap_locked()
            elif scope == "session":
                sess = self._session.setdefault(session_id, {})
                # Provenance precedence: a text mention (user_pointed) never
                # overwrites an existing entry's origin; a button click always may.
                if origin != "user_pointed" or canonical_path not in sess:
                    sess[canonical_path] = origin
                self._touch_locked(self._session, session_id)
                self._evict_over_cap_locked()
            else:  # project
                entries = self._read_project_locked()
                if not any(e["path"] == canonical_path for e in entries):
                    entries.append({"path": canonical_path, "granted_at": self._now()})
                    self._write_project_locked(entries)

    def revoke(self, canonical_path: str, session_id: str, scope: str) -> None:
        if scope not in _VALID_SCOPES:
            raise ValueError(f"invalid grant scope: {scope!r} (must be one of {sorted(_VALID_SCOPES)})")
        with self._lock:
            if scope == "once":
                self._once.get(session_id, set()).discard(canonical_path)
            elif scope == "session":
                self._session.get(session_id, {}).pop(canonical_path, None)
            else:  # project
                entries = self._read_project_locked()
                remaining = [e for e in entries if e["path"] != canonical_path]
                if len(remaining) != len(entries):
                    self._write_project_locked(remaining)

    def _match_locked(
        self, canonical_path: str, session_id: str
    ) -> tuple[str, str, str] | None:
        """Find the grant authorizing ``canonical_path``, or None.

        PURE -- ONE matching loop, zero bookkeeping: no consumption, no LRU
        touch, no eviction. Returns ``(scope, matched_path, origin)``.

        This is the SHARED matcher behind ``is_granted`` and ``granted_origin``,
        extracted so the two can never disagree about WHICH grant matched while
        disagreeing about whether to spend it. The alternative shapes both fail:
        a ``granted_origin`` that delegates to ``is_granted`` inherits its
        mutations (a drawn label would consume a once-grant), and one that
        duplicates the loop drifts from the matching ``is_granted`` actually
        uses (a subpath grant would silently resolve to the wrong origin, or to
        none). The mutations live at the CALLER's level instead.

        Precedence is EXACTLY as it has always been: once -> session ->
        project, first match wins. The once branch is checked first on purpose;
        a path matching both a once- and a session-grant must spend the once
        one, or the leftover could authorize a LATER matching action.
        once/project grants are always scope-button-originated (see ``grant``),
        so only the session map carries a recorded origin.
        """
        # once: single-shot (the CALLER consumes; matching does not).
        once_paths = self._once.get(session_id)
        if once_paths:
            for p in list(once_paths):
                if is_under(canonical_path, p):
                    return ("once", p, "scope_button")
        # session: lives for the process, and carries the grant's provenance.
        if session_id in self._session:
            for p, origin in self._session[session_id].items():
                if is_under(canonical_path, p):
                    return ("session", p, origin)
        # project: read-through from the JSON file. Deliberately does NOT touch
        # (the asymmetry predates this extraction: a project grant is not
        # session state, so it has no LRU position to refresh).
        for entry in self._read_project_locked():
            if is_under(canonical_path, entry["path"]):
                return ("project", entry["path"], "scope_button")
        return None

    def is_granted(self, canonical_path: str, session_id: str) -> bool:
        with self._lock:
            match = self._match_locked(canonical_path, session_id)
            if match is None:
                return False
            scope, matched_path, _origin = match
            if scope == "once":
                # Consume: a once grant authorizes exactly one hit.
                once_paths = self._once.get(session_id)
                if once_paths is not None:
                    once_paths.discard(matched_path)
                self._touch_locked(self._once, session_id)  # F4: hit = active
            elif scope == "session":
                self._touch_locked(self._session, session_id)  # F4: hit = active
            return True

    def granted_origin(self, canonical_path: str, session_id: str) -> str | None:
        """The PROVENANCE of the grant authorizing ``canonical_path``
        ("user_pointed" | "scope_button"), or None when nothing grants it.

        MUTATES NOTHING -- this is a read, and drawing a label must never spend
        a user's single-shot grant nor refresh a session's LRU position (a
        touching lookup would extend a permission's lifetime, and protect its
        grants from eviction, because a card rendered some text).

        Consumers wanting to know WHY a location is granted must ask HERE
        rather than infer it from which reachability arm fired:
        ``permission_engine.seed_pointed_grants`` writes every user-pointed
        path INTO this store before any tool is checked, so a pointed path is
        also a stored grant and any arm-based guess reports a scope-button
        consent the user never gave. The store also settles precedence when a
        path is both clicked and named (see ``grant``), so reading it here
        cannot contradict what the grants panel lists for the same grant.
        """
        with self._lock:
            match = self._match_locked(canonical_path, session_id)
            return None if match is None else match[2]

    def live_grants(self, session_id: str) -> list[dict]:
        with self._lock:
            out: list[dict] = []
            # session grants carry their recorded origin; once/project are always
            # scope-button-originated (T1-e1-R2 provenance -- see grant()).
            for p, origin in self._session.get(session_id, {}).items():
                out.append({"path": p, "scope": "session", "origin": origin})
            for p in self._once.get(session_id, ()):
                out.append({"path": p, "scope": "once", "origin": "scope_button"})
            for entry in self._read_project_locked():
                out.append({"path": entry["path"], "scope": "project",
                            "granted_at": entry.get("granted_at"), "origin": "scope_button"})
            return out

    # -- project-file persistence (lock already held by every caller above) --

    def _read_project_locked(self) -> list[dict]:
        if not self._project_file.exists():
            return []
        try:
            with open(self._project_file, "r", encoding="utf-8") as f:
                data = json.load(f)
            grants = data.get("grants", []) if isinstance(data, dict) else []
            return [g for g in grants if isinstance(g, dict) and isinstance(g.get("path"), str)]
        except Exception as exc:
            logger.warning("confinement grant store: corrupt project file %s (%r) -- treating as empty", self._project_file, exc)
            return []

    def _write_project_locked(self, entries: list[dict]) -> None:
        self._project_file.parent.mkdir(parents=True, exist_ok=True)
        ordered = sorted(entries, key=lambda e: e["path"])
        tmp = self._project_file.with_suffix(".json.tmp")
        from server.engine_rebuild.confinement.protected_integrity import write_json_trusted  # lazy: no load-time cycle
        write_json_trusted(self._project_file, {"grants": ordered},  # pathfloors item 13
                           atomic=True, newline=True, tmp=tmp,
                           indent=2, ensure_ascii=False, sort_keys=True)

    @staticmethod
    def _now() -> str:
        return datetime.datetime.now(datetime.timezone.utc).isoformat()
