# server/engine_rebuild/confinement/audit_log.py
"""Append-only per-session security audit stream + high-autonomy exit digest (spec §6.6).

Lifecycle (lens 2, all three answered): GROWS one JSON line per consequential
verdict; BOUNDED by max_bytes_per_session (oldest lines dropped on overflow) and
max_sessions (oldest session files pruned); DELETED oldest-first automatically,
plus user-deletable (plain files).

Never contains secret VALUES (lens 3): paths and reason templates only, plus a
defensive token-shape scrub on every string field before write.

Concurrency: one process-wide lock (the same discipline as mode_state); writes
are line-atomic under it. Cross-process concurrency is out of scope (single
server process owns the relay dir).
"""
from __future__ import annotations

import json
import re
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from server.engine_rebuild.key_shapes import KEY_SHAPES

# Key shapes: the one shared list (server/engine_rebuild/key_shapes.py).
_TOKEN_SHAPES = KEY_SHAPES

_HIGH_AUTONOMY_MODES = ("auto", "bypass")  # ADR-053 promote set

# e1s-R3 [D]: cap the forensic tamper payload. `record_tamper` records the raw
# displaced bytes of a tampered protected file; an unbounded displacement of a
# large file produces one giant JSON line that, being the NEWEST line, would make
# `_enforce_size_cap` (newest-first) wipe the whole session trail. 64 KB keeps a
# usable forensic prefix while guaranteeing the line stays a bounded fraction of
# any realistic session cap.
_MAX_DISPLACED_BYTES = 64 * 1024


def _scrub(text: Optional[str]) -> Optional[str]:
    if not text:
        return text
    return _TOKEN_SHAPES.sub("[scrubbed]", text)


def _cap_displaced(text: Optional[str]) -> Optional[str]:
    """Bound a displaced-content string to ``_MAX_DISPLACED_BYTES`` (e1s-R3 [D]),
    appending a byte-count truncation marker. Measured in UTF-8 bytes (the write
    encoding) and sliced on a byte boundary with ``errors="ignore"`` so a multibyte
    character straddling the cut is dropped rather than corrupted. No-op for empty
    or already-small content."""
    if not text:
        return text
    raw = text.encode("utf-8")
    if len(raw) <= _MAX_DISPLACED_BYTES:
        return text
    dropped = len(raw) - _MAX_DISPLACED_BYTES
    prefix = raw[:_MAX_DISPLACED_BYTES].decode("utf-8", errors="ignore")
    return f"{prefix}...[truncated {dropped} bytes]"


class AuditLog:
    def __init__(
        self,
        base_dir: Path,
        *,
        max_bytes_per_session: int = 512_000,
        max_sessions: int = 50,
    ) -> None:
        self._base = Path(base_dir)
        self._max_bytes = max_bytes_per_session
        self._max_sessions = max_sessions
        self._lock = threading.Lock()

    def _path(self, session_id: str) -> Path:
        # session ids are engine-minted (uuid-ish); defensively strip separators.
        safe = re.sub(r"[^A-Za-z0-9_-]", "_", session_id) or "_"
        return self._base / f"{safe}.jsonl"

    def record(
        self,
        session_id: str,
        *,
        mode: str,
        tool_name: str,
        tier: str,
        never_auto: bool,
        promoted: bool,
        reason: str,
        resolved_path: Optional[str],
        a3_verdict: Optional[str] = None,
        a3_reason: Optional[str] = None,
        grant_applied: Optional[str] = None,
        a3_substitution: Optional[str] = None,
        a3_bypass_denied: bool = False,
        a3_consult_status: Optional[str] = None,
        decision_outcome: Optional[str] = None,
        bypass_wall: Optional[str] = None,
    ) -> None:
        # A3 overseer fields (invariant 7 "rule generator"): additive + optional so
        # every pre-A3 call site keeps working unchanged. Present (possibly null) on
        # every entry; a promoted=True row carrying a3_verdict="card" is exactly the
        # A3-vs-rule-layer DISAGREEMENT the deterministic catalog mines from.
        # grant_applied (T1-e1 T2): "<card_kind>:<scope>" on an approval that the
        # user turned into a remembered grant (once/session/project) -- the forensic
        # record of WHEN a jail boundary was widened, by whom (the human accept).
        # a3_bypass_denied (A3-R4 CQ#1 fold): True on a bypass row whose action the
        # reviewer REFUSED -- the tier deliberately stays the pass-through SAFE_AUTO
        # on that row, so THIS field is the self-describing 'did it actually run'
        # discriminator; filtering on tier alone over-counts what executed.
        # a3_substitution (A3-R3): "<original_reviewer_id>:<failure_kind>-><fallback_id>"
        # when a reachability failure of the configured reviewer was covered by a
        # stand-in reviewer -- the forensic record of WHEN review was failed over, and
        # from whom to whom (the availability-over-pause trade-off's compensating control).
        # a3_consult_status (A3-R6 / ADR-064 dec 3): the explicit consult outcome --
        # not_in_band / marker_free_skipped / disabled / verdict /
        # failed_after_failover:<kind> / advisory_failed:<kind>. This ENDS the a3_verdict
        # overload: a null a3_verdict paired with a "failed_after_failover:*" status is a
        # band action that ran or carded with NO reviewer input (was previously
        # indistinguishable from a routine marker-free skip). Null only when A3 never ran
        # at all (effect resolution failed before the consult).
        # decision_outcome (approval-surface T1): the USER'S resolution of an approval
        # card -- "accepted" / "accepted:<scope>" / "denied" / "steered" / "interrupted"
        # -- or "granted:pointed" for a jail widening that never showed a card at all.
        # Null on every non-decision row (the card event itself, promotions, blocks), so
        # it doubles as the decision-history panel's row filter.
        from server.engine_rebuild.confinement.bypass_walls import wall_from_reason

        if bypass_wall is None and mode == "bypass":
            bypass_wall = wall_from_reason(reason)
        entry = {
            "ts": datetime.now(timezone.utc).isoformat(),
            "mode": mode,
            "tool_name": tool_name,
            "tier": tier,
            "never_auto": never_auto,
            "promoted": promoted,
            "reason": (_scrub(reason) or "")[:300],   # scrubbed whole, then cut (F3)
            "resolved_path": _scrub(resolved_path),
            "a3_verdict": a3_verdict,
            "a3_reason": _scrub(a3_reason),
            "grant_applied": grant_applied,
            "a3_substitution": _scrub(a3_substitution),
            "a3_bypass_denied": bool(a3_bypass_denied),
            "a3_consult_status": a3_consult_status,
            "decision_outcome": decision_outcome,
            "bypass_wall": bypass_wall,
        }
        line = json.dumps(entry, ensure_ascii=True) + "\n"
        with self._lock:
            self._base.mkdir(parents=True, exist_ok=True)
            path = self._path(session_id)
            # O(1) gate: the session-file COUNT only grows when a new session file
            # is created, so the retention sweep (a max_sessions-file stat scan)
            # only needs to run then -- not on every append to an existing session.
            is_new_session = not path.exists()
            with open(path, "a", encoding="utf-8") as f:
                f.write(line)
            self._enforce_size_cap(path)
            if is_new_session:
                self._enforce_session_retention()

    def record_tamper(
        self,
        session_id: str,
        *,
        mode: str,
        tool_name: str,
        event: str,
        entries: list,
    ) -> None:
        """Record a protected-file tamper-and-restore (T1-e1s R2 -- additive audit
        vocabulary). A distinct entry SHAPE from ``record`` (no tier/verdict fields,
        so ``digest`` -- which counts on ``tier`` -- ignores it): it carries the
        acting ``tool_name``, the ``event`` token (``protected_tamper_restored``), and
        one ``entries`` row per restored path {path, kind, restored, displaced_content}.
        The displaced content is the FORENSIC record of the tampered bytes; it is
        token-shape-scrubbed like every other string field before write. Best-effort:
        never raises into the caller (mirrors ``record``'s posture -- an audit failure
        must not block or alter the restore)."""
        scrubbed_entries = []
        for e in entries if isinstance(entries, list) else ():
            if not isinstance(e, dict):
                continue
            scrubbed_entries.append({
                "path": _scrub(e.get("path")),
                "kind": e.get("kind"),
                "restored": bool(e.get("restored")),
                # e1s-R3 [D]: scrub THEN cap -- an unbounded displacement of a large
                # protected file must not become a line that wipes the whole trail.
                "displaced_content": _cap_displaced(_scrub(e.get("displaced_content"))),
            })
        entry = {
            "ts": datetime.now(timezone.utc).isoformat(),
            "mode": mode,
            "tool_name": tool_name,
            "event": event,
            "entries": scrubbed_entries,
        }
        line = json.dumps(entry, ensure_ascii=True) + "\n"
        try:
            with self._lock:
                self._base.mkdir(parents=True, exist_ok=True)
                path = self._path(session_id)
                is_new_session = not path.exists()
                with open(path, "a", encoding="utf-8") as f:
                    f.write(line)
                self._enforce_size_cap(path)
                if is_new_session:
                    self._enforce_session_retention()
        except OSError:
            pass  # forensic record is best-effort; the restore already landed

    def _enforce_size_cap(self, path: Path) -> None:
        try:
            if path.stat().st_size <= self._max_bytes:
                return
            lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
            kept: list[str] = []
            total = 0
            for ln in reversed(lines):          # keep newest-first
                total += len(ln.encode("utf-8"))
                if total > self._max_bytes:
                    break
                kept.append(ln)
            if not kept and lines:
                # e1s-R3 [D] retain-newest floor: if even the single newest line
                # exceeds the cap, keep it anyway -- never write "" (an empty file
                # would destroy the tamper record that documents the event plus
                # every prior verdict). Bounding displaced_content (above) keeps this
                # retained line a bounded fraction of any realistic session.
                kept.append(lines[-1])
            from server.engine_rebuild.confinement.protected_integrity import (  # lazy: no load-time cycle
                TamperedDuringSave, write_text_trusted)
            try:
                write_text_trusted(path, "".join(reversed(kept)))  # pathfloors item 13: the trim is ours
            except TamperedDuringSave:
                pass  # a running command changed the log: put back; the next append trims
        except OSError:
            pass  # cap enforcement is best-effort; the append already landed

    def _enforce_session_retention(self) -> None:
        try:
            files = sorted(self._base.glob("*.jsonl"), key=lambda p: p.stat().st_mtime)
            from server.engine_rebuild.confinement.protected_integrity import (  # lazy: no load-time cycle
                TamperedDuringSave, trusted_write)
            while len(files) > self._max_sessions:
                victim = files.pop(0)
                try:
                    with trusted_write(victim) as save:   # pathfloors item 13: retention is ours
                        victim.unlink(missing_ok=True)
                        save.wrote(victim, None)
                except TamperedDuringSave:
                    continue  # a running command changed it: put back, kept this time
        except OSError:
            pass

    def digest(self, session_id: str, *, modes: tuple[str, ...] = _HIGH_AUTONOMY_MODES) -> dict:
        """Counts for entries recorded while in *modes* (default: the high-autonomy set).

        SEMANTIC (deliberate, Helper-confirmed): auto_ran counts PROMOTED
        SAFE_AUTO only -- "what autonomy enabled", i.e. actions that would have
        asked in a lower mode. Natively-safe reads are excluded on purpose; the
        UI label matches this ("auto-ran (would have asked)").

        SEMANTIC -- `carded` counts CARD-SHOWN events ONLY (R1-a, approval-surface
        CQ#2). One approval card can write up to THREE ASK_USER rows: the card
        event itself, then a `decision_outcome` row (the user's resolution) and a
        `grant_applied` row (the remembered grant that resolution minted). The
        latter two are CONSEQUENCES of the same card, not additional cards, so
        they are excluded -- otherwise the exit digest reports one card as two or
        three. This also corrects a PRE-EXISTING double-count: `grant_applied`
        rows have been written by `_apply_grant_on_accept` since T1-e1, so every
        scope-accept already inflated `carded` by one before the decision row
        existed. A pointed grant (`decision_outcome="granted:pointed"`) is
        likewise excluded -- it never showed a card at all ("pointing IS the
        grant", spec Half A2)."""
        auto_ran = carded = refused = 0
        path = self._path(session_id)
        with self._lock:
            try:
                text = path.read_text(encoding="utf-8")
            except OSError:
                text = ""
        for ln in text.splitlines():
            try:
                e = json.loads(ln)
            except ValueError:
                continue
            if e.get("mode") not in modes:
                continue
            if e.get("tier") == "BLOCK":
                refused += 1
            elif e.get("tier") == "SAFE_AUTO" and e.get("promoted"):
                auto_ran += 1
            elif (
                e.get("tier") == "ASK_USER"
                and not e.get("decision_outcome")
                and not e.get("grant_applied")
            ):
                carded += 1
        return {"auto_ran": auto_ran, "carded": carded, "refused": refused, "modes": list(modes)}

    def entries(self, session_id: str, *, limit: int = 200) -> list[dict]:
        """NEWEST-FIRST parsed entries for one session, capped at ``limit``.

        The user-facing decision-history read (the panel's only data source).
        Read-only + fail-safe like ``digest``: an unreadable file, an unknown
        session, or a corrupt line yields fewer entries, never an exception.
        The on-disk size cap already bounds the file, so ``limit`` is a
        response bound, not a retention policy."""
        path = self._path(session_id)
        with self._lock:
            try:
                text = path.read_text(encoding="utf-8")
            except OSError:
                return []
        out: list[dict] = []
        for ln in reversed(text.splitlines()):
            if not ln.strip():
                continue
            try:
                e = json.loads(ln)
            except ValueError:
                continue          # a torn/corrupt line never blanks the history
            out.append(e)
            if len(out) >= limit:
                break
        return out
