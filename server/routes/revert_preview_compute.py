"""
Rebuild Engine -- Revert Preview Computation (pure, side-effect free).

Holds the read-only computation that builds a ``RevertPreviewResponse``
payload for ``POST /api/engine-rebuild/revert/preview``. Extracted from
``server/routes/engine_rebuild_revert.py`` in Sprint 12 Wave 1A Task 1A-4d
as a mandatory Section 9 pre-decomp: the route module was approaching the
1000-line hard ceiling and Task 1A-4e adds per-card path logic.

The module's public surface is intentionally small: ``compute_revert_preview``
plus the helpers that contribute to it. Everything here is pure -- no HTTP
plumbing, no state-machine writes, no token issuance. Callers compose this
module's output with their own side-effecting layers (the route hands the
returned dict to the HTTP wrapper after attaching ``confirm_token``).

The comparator that anchors ``affected_files`` to ``chat[at_message_index]``
is parsed-datetime-based to defend against the heterogeneous timestamp
formats that the upstream writers persist:

- ``server/engine_rebuild/staging.py:488`` writes EditLog records with
  TZ-aware UTC ``datetime.now(timezone.utc).isoformat()`` (offset-aware).
- ``server/routes/stream_persistence.py:93`` writes assistant messages with
  TZ-aware UTC (offset-aware).
- ``server/routes/chat.py:400`` writes user messages with NAIVE local time
  ``datetime.now().isoformat()`` (no offset).

A naive lex-string comparison was correct on a UTC host (where local time
prints with the same offset) but silently shifted the inclusion window by
the host's UTC offset on any non-UTC host -- the same severity class as
the Task 1A-3 Dev1 affected_files defect. The fix is to parse both sides
into ``datetime`` instances and compare as datetimes; when either side is
naive, attach ``tzinfo=timezone.utc`` so the comparison is well-defined.

The naive=>UTC convention is a defensive default until upstream writers
are harmonized (tracked for a future sprint; Task 1A-4d does not modify
the producers per LA scope).

The boundary remains inclusive (``>=``) per spec Section 5.2.

Sprint 12 Wave 1A Task 1A-4e additionally hoists the chat-file read out
of ``_anchor_timestamp_at_message`` and ``_summarize_discarded_messages``
into a single eager read at the top of ``compute_revert_preview``. The
``fork_and_rewind`` scope previously read the chat JSON twice -- once
for the anchor lookup, once for the discarded-message summary -- which
was wasted disk I/O on every preview that hit that scope.
``_anchor_timestamp_at_message`` gained an optional ``messages`` keyword
so the eager-loaded list can be threaded through without changing the
helper's standalone-read call shape (callers that pass nothing still
get a fresh load).
"""

from __future__ import annotations

import difflib
import json
import logging
import os
from datetime import datetime, timezone
from pathlib import Path

from server.engine_rebuild.edit_log import (
    FileEditRecord,
    get_default_edit_log,
    resolve_chat_uuid,
)
# Track-3 S2: the glob + sanitize_session_component the old name-derived sentinel
# resolver used are GONE -- the chat: sentinel resolves exact-match-by-chat_uuid
# via resolve_chat_uuid (one file per chat).
from server.core.chat_io import load_chat_messages


_log = logging.getLogger(__name__)


# Truncation-message preview cap (Section 5.1: discarded_previews up to 5 entries).
_DISCARDED_PREVIEW_CAP = 5
_DISCARDED_PREVIEW_TEXT_LEN = 80


# ===================================================================
# Chat-file readers + content extractors
# ===================================================================


def _read_chat_messages(chat_filename: str, chats_dir: str) -> list[dict]:
    """Load message array from a chat file; return [] on absence/error.

    A missing chat must not 500 the preview; the modal degrades to "no
    messages to discard." Routes through the chat_io chokepoint so the wrapped
    ``{chat_uuid, messages}`` envelope is tolerated (fail-safe: missing /
    corrupt / non-envelope -> []).
    """
    _uuid, messages = load_chat_messages(Path(chats_dir) / chat_filename)
    return messages


def _extract_text_preview(content) -> str:
    """First text segment from message content (string or typed-part array)."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        for part in content:
            if isinstance(part, dict) and part.get("type") == "text":
                text = part.get("text")
                if isinstance(text, str):
                    return text
    return ""


def _summarize_discarded_messages(messages: list[dict], at_index: int) -> dict:
    """Build the affected_messages payload for fork-bearing scopes."""
    discarded = messages[at_index + 1:] if at_index >= 0 else []
    user_count = sum(1 for m in discarded if m.get("role") == "user")
    ai_count = sum(1 for m in discarded if m.get("role") == "assistant")
    previews = []
    for msg in discarded[:_DISCARDED_PREVIEW_CAP]:
        role = msg.get("role")
        if role in ("user", "assistant"):
            text = _extract_text_preview(msg.get("content"))
            previews.append({"role": role, "text_preview": text[:_DISCARDED_PREVIEW_TEXT_LEN]})
    return {
        "user_count": user_count,
        "ai_count": ai_count,
        "discard_from_index": at_index + 1,
        "discarded_previews": previews,
    }


# ===================================================================
# EditLog filtering (timestamp-correlated; format-tolerant comparator)
# ===================================================================


def _parse_iso_to_aware_utc(ts: str) -> datetime | None:
    """Parse an ISO-8601 timestamp string and return a TZ-aware UTC datetime.

    Accepts both naive (``2026-01-01T00:00:00``) and TZ-aware
    (``2026-01-01T00:00:00+00:00``) ISO-8601 forms. Naive inputs are
    treated as UTC (defensive convention; documented in module header).
    A trailing ``"Z"`` is normalized to ``"+00:00"`` so Python <3.11
    ``fromisoformat`` accepts it; on 3.11+ both forms parse natively
    without the swap, but the substitution remains harmless.

    Returns ``None`` on any parse failure. Callers degrade to the lex
    fallback rather than masking the malformed input.
    """
    if not isinstance(ts, str) or not ts:
        return None
    candidate = ts.replace("Z", "+00:00") if ts.endswith("Z") else ts
    try:
        parsed = datetime.fromisoformat(candidate)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed


def _timestamp_at_or_after(record_iso: str, anchor_iso: str) -> bool:
    """Return True iff ``record_iso >= anchor_iso`` after datetime parsing.

    Defensive fallback: if either side fails to parse as ISO-8601, fall
    back to the lex-string comparison and emit a warning. This keeps the
    preview functional under producer drift while flagging the drift to
    operators. The fallback path is bug-bait by design -- if it ever
    triggers in production, an upstream writer has drifted off canonical
    form and needs harmonization, not silent breakage.

    Boundary is inclusive (``>=``) per spec Section 5.2; an EditLog
    record whose timestamp equals the chat anchor IS included.
    """
    record_dt = _parse_iso_to_aware_utc(record_iso)
    anchor_dt = _parse_iso_to_aware_utc(anchor_iso)
    if record_dt is None or anchor_dt is None:
        _log.warning(
            "revert preview comparator: ISO parse failed (record=%r anchor=%r); "
            "falling back to lex comparison",
            record_iso,
            anchor_iso,
        )
        return record_iso >= anchor_iso
    return record_dt >= anchor_dt


def _find_record_by_id(session_id: str, op_id: str) -> FileEditRecord | None:
    """Return the FileEditRecord whose edit_id matches in this session."""
    if not op_id:
        return None
    for record in get_default_edit_log().all_records_for_session(session_id):
        if record.edit_id == op_id:
            return record
    return None


def _resolve_session_ids_for_chat_sentinel(session_id: str) -> list[str]:
    """Route-side TWIN of ``EditLog._resolve_session_ids`` (Track-3 S2).

    Resolves a ``chat:<filename>`` sentinel EXACTLY to the chat's minted
    ``chat_uuid`` via the one ``resolve_chat_uuid`` seam -- no glob, no
    name-derivation, no over-match bleed. The EditLog is now partitioned on
    ``chat_uuid`` (one file per chat; agent is a record field), so a chat-scoped
    revert reads that single file. A real (non-sentinel) session_id passes
    through unchanged. An absent / bare / re-minted chat resolves to ``[]``
    (graceful -- the orphan-edge: "No files affected" rather than a crash).
    """
    if not isinstance(session_id, str) or not session_id.startswith("chat:"):
        return [session_id]
    chat_uuid = resolve_chat_uuid(session_id[len("chat:"):].strip())
    return [chat_uuid] if chat_uuid else []


def _affected_files_for_session(
    session_id: str,
    *,
    min_timestamp_iso: str | None = None,
) -> list[FileEditRecord]:
    """Live EditLog records for a session, oldest first.

    Spec Section 5.2: ``min_timestamp_iso`` filters to records whose
    ``timestamp_iso >= min_timestamp_iso`` (INCLUSIVE tie-break). The
    comparison is parsed-datetime-based via ``_timestamp_at_or_after``;
    the comparator handles naive vs TZ-aware mismatches by treating
    naive inputs as UTC. Section 7.11 per-card pops are absent by
    EditLog construction.

    ``session_id`` may be a real session_id ('soul__gemini-3-5-flash-a1s7')
    or the frontend sentinel 'chat:<filename>' used when no live session
    is available. The sentinel is resolved to the union of all EditLog
    sessions for that chat file; see ``_resolve_session_ids_for_chat_sentinel``.
    """
    resolved = _resolve_session_ids_for_chat_sentinel(session_id)
    log = get_default_edit_log()
    records: list[FileEditRecord] = []
    for sid in resolved:
        records.extend(log.all_records_for_session(sid))
    # Records are timestamp-ordered within each session; preserve global
    # chronological order when unioning across multiple sessions so the
    # collation oldest-pick logic in _collate_records_to_file_actions sees
    # the genuinely-oldest record per path.
    records.sort(key=lambda r: r.timestamp_iso)
    if min_timestamp_iso is None:
        return records
    return [r for r in records if _timestamp_at_or_after(r.timestamp_iso, min_timestamp_iso)]


def _user_deleted_role_ids(audit_log_path: str) -> set[str]:
    """Role IDs the user deleted manually via settings (actor=='user').

    Reads ``role_audit.log.jsonl`` and returns the set of role_ids whose
    most recent action was a delete by the user. AI tool deletes
    (actor='ai') are NOT in this set -- those are revertible.

    The most-recent-action filter prevents a stale state: if a role was
    deleted by the user, then re-created by the AI, then deleted again
    by the AI, the user's intent is to KEEP it deleted -- which matches
    the AI's most recent action so it ends up not in the set, and the
    revert handles it normally. The set captures only roles where the
    user's manual delete is the LAST word.

    Returns an empty set on missing/unreadable audit log.
    """
    deleted_by_user: dict[str, str] = {}  # role_id -> last action actor
    try:
        with open(audit_log_path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    entry = json.loads(line)
                except (json.JSONDecodeError, ValueError):
                    continue
                if not isinstance(entry, dict):
                    continue
                action = entry.get("action")
                actor = entry.get("actor")
                role_id = entry.get("role_id")
                if not isinstance(role_id, str):
                    continue
                # Track the most-recent (action, actor) per role_id by
                # iterating the JSONL append-only log in order.
                if action == "delete" and actor == "user":
                    deleted_by_user[role_id] = "user"
                else:
                    # Any later action (create/update/delete by AI, or by
                    # user but not a delete) supersedes a prior user delete.
                    deleted_by_user.pop(role_id, None)
    except (OSError, FileNotFoundError):
        return set()
    return set(deleted_by_user.keys())


def _apply_user_delete_filter(target_json: dict, user_deleted: set[str]) -> dict:
    """Strip user-deleted role keys from a target roles dict.

    Used to compute the EFFECTIVE revert target: the user manually deleted
    these roles AFTER they existed in pre_content, so reverting the file
    bytewise would naively bring them back -- which is not what the user
    wants. The filtered target keeps the AI-create undos but respects the
    user's manual deletes.
    """
    if not user_deleted:
        return target_json
    return {k: v for k, v in target_json.items() if k not in user_deleted}


def _extract_role_changes(
    target_content: str,
    current_content: str,
    *,
    audit_log_path: str | None = None,
) -> list[dict]:
    """Diff two roles.json snapshots; return one entry per changed role.

    Each entry shape: ``{role_id, name, action}`` where ``action`` is:
      - ``delete``   -- role exists in current but not in target (revert removes it)
      - ``restore``  -- role exists in target but not in current (revert recreates it)
      - ``modify``   -- role exists in both with different content (revert overwrites)

    Manually-deleted-by-user roles (per the audit log) are EXCLUDED from
    the 'restore' set because reverting them would override the user's
    explicit intent to delete.

    Returns an empty list when either snapshot is unparseable or not a dict.
    """
    try:
        target = json.loads(target_content) if target_content else {}
        current = json.loads(current_content) if current_content else {}
    except (json.JSONDecodeError, ValueError):
        return []
    if not isinstance(target, dict) or not isinstance(current, dict):
        return []

    user_deleted = _user_deleted_role_ids(audit_log_path) if audit_log_path else set()
    # Apply the same filter to the target view: we don't surface user-deleted
    # roles as restorable because the actual revert (also filtered) will not
    # restore them.
    target = _apply_user_delete_filter(target, user_deleted)

    def _display_name(role_id: str, role_obj) -> str:
        if isinstance(role_obj, dict):
            name = role_obj.get("name")
            if isinstance(name, str) and name.strip():
                return name
        return role_id

    changes: list[dict] = []
    target_ids = set(target.keys())
    current_ids = set(current.keys())

    for rid in sorted(current_ids - target_ids):
        changes.append({
            "role_id": rid,
            "name": _display_name(rid, current.get(rid)),
            "action": "delete",
        })
    for rid in sorted(target_ids - current_ids):
        changes.append({
            "role_id": rid,
            "name": _display_name(rid, target.get(rid)),
            "action": "restore",
        })
    for rid in sorted(target_ids & current_ids):
        if target.get(rid) != current.get(rid):
            changes.append({
                "role_id": rid,
                "name": _display_name(rid, current.get(rid)),
                "action": "modify",
            })
    return changes


def _compute_filtered_roles_target(
    pre_content: str,
    audit_log_path: str | None,
) -> str | None:
    """Return pre_content with user-deleted roles stripped, or None if unparseable.

    The output is used both for the diff_stats line counts in the preview
    AND for the actual revert content written to disk so the user's manual
    deletes survive the revert. Falls back to None when pre_content is not
    valid JSON (caller uses the raw pre_content unchanged in that case).
    """
    if not pre_content or not audit_log_path:
        return None
    try:
        parsed = json.loads(pre_content)
    except (json.JSONDecodeError, ValueError):
        return None
    if not isinstance(parsed, dict):
        return None
    user_deleted = _user_deleted_role_ids(audit_log_path)
    if not user_deleted:
        return None
    filtered = _apply_user_delete_filter(parsed, user_deleted)
    # Match _save_roles formatting (json.dump with indent=2, default
    # ensure_ascii=True) so the diff_stats line counts reflect a true
    # revert-vs-current diff rather than serialization-format drift.
    return json.dumps(filtered, indent=2)


def _resolve_record_abs(record: FileEditRecord) -> str:
    """Track-3 S4: resolve a record's persisted (possibly relative) key to the
    current-absolute path for disk classification + display.

    The recorder persists in-root edits PROJECT-RELATIVE (move-stable); the
    preview path classifies against disk and surfaces the path to the frontend,
    so it must resolve the stored key against the active project root via
    ``to_target`` -- exactly as the revert read-side does. Falls back to the raw
    stored value (legacy absolute / uncoupled state) so preview never crashes.
    """
    from server.engine_rebuild.portable_revert_path import to_target, current_root_and_uuid
    _root, _ = current_root_and_uuid()
    resolved = to_target(record.path, record.path_portable, _root)
    return resolved if resolved is not None else record.path


def _record_to_affected_entry(record: FileEditRecord) -> dict:
    """One ``affected_files`` row: path + action + (optional) diff_stats."""
    entry: dict = {
        "path": _resolve_record_abs(record),
        "action": "delete" if record.is_create else "restore",
    }
    if not record.is_create:
        # Approximate diff: pre_content line count as added; without stored
        # post_content we cannot compute removed precisely. The action label
        # is the load-bearing field; stats are advisory.
        entry["diff_stats"] = {"added": len(record.pre_content.splitlines()), "removed": 0}
    return entry


def _collate_records_to_file_actions(records: list[FileEditRecord]) -> list[dict]:
    """Per-file net-action collation per spec Section 5.6 (Sprint 12.5).

    Groups records by realpath, picks the oldest per group as the source of
    pre-revert state, computes net action against current disk content,
    filters no-ops. Returns at most one entry per distinct file.
    """
    if not records:
        return []

    # Group by canonical path. Track-3 S4: resolve the persisted (possibly
    # project-relative) key to the current-absolute path before realpath so the
    # disk classification + grouping operate on the real on-disk location, not
    # a CWD-relative miss.
    groups: dict[str, list[FileEditRecord]] = {}
    for r in records:
        key = os.path.realpath(_resolve_record_abs(r))
        groups.setdefault(key, []).append(r)

    actions: list[dict] = []
    for canonical_path, group in groups.items():
        oldest = min(group, key=lambda r: r.timestamp_iso)
        target_content = oldest.pre_content  # state to which we'd revert
        was_create = oldest.is_create

        # S6c chokepoint A: the drift baseline is the AI's LAST-LEFT state --
        # the group's MOST-RECENT post_content_hash, NOT the oldest record.
        # (oldest feeds target_content, the revert DESTINATION.) Baselining on
        # the oldest re-opens a multi-edit false-drift on a clean, legitimately
        # revertable file (locked by test_collate_multiedit_uses_most_recent_
        # baseline_NOT_oldest). The annotation is ADVISORY -- never gates
        # execute (AC4); the Phase-0 drift gate stays the sole data-safety
        # authority.
        newest = max(group, key=lambda r: r.timestamp_iso)
        _drift_baseline = newest.post_content_hash
        from server.engine_rebuild.revert_engine_redux import drift_skip_annotation

        def _annotated(entry: dict) -> dict:
            # recreate / restore-of-absent entries: file not on disk -> the
            # helper's read fails -> (False, None) naturally. delete /
            # restore-of-existing: the helper reads + drift/binary-checks.
            ws, reason = drift_skip_annotation(canonical_path, _drift_baseline)
            entry["will_skip"] = ws
            entry["skip_reason"] = reason
            return entry

        currently_exists = os.path.exists(canonical_path)

        if was_create:
            # The file did not exist before the revert window.
            # Check if there's a DELETE record in the group — if the AI
            # created then deleted the file in the same window, the net
            # action depends on current disk state:
            has_delete_in_window = any(r.operation == "delete" for r in group)

            if not currently_exists and not has_delete_in_window:
                # File was created by AI and already deleted externally.
                # No action needed — desired state achieved.
                continue

            if not currently_exists and has_delete_in_window:
                # AI created the file then deleted it. The user wants to
                # undo the deletion (restore to pre-delete state). Find
                # the content just before the delete.
                if newest.operation == "delete" and newest.pre_content:
                    actions.append(_annotated({
                        "path": canonical_path,
                        "net_action": "restore",
                        "diff_stats": {
                            "added": len(newest.pre_content.splitlines()) if newest.pre_content else 0,
                            "removed": 0,
                        },
                    }))
                    continue
                # Delete record has empty pre_content — file was empty.
                # Still show it so user sees it was affected.
                actions.append(_annotated({
                    "path": canonical_path,
                    "net_action": "restore",
                    "diff_stats": {"added": 0, "removed": 0},
                }))
                continue

            # File still exists — net action is delete (undo creation).
            actions.append(_annotated({
                "path": canonical_path,
                "net_action": "delete",
                "diff_stats": {"added": 0, "removed": 0},
            }))
            continue

        # is_create=False: file pre-existed; net action is restore
        if currently_exists:
            try:
                current_content = open(canonical_path, encoding="utf-8").read()
            except (OSError, UnicodeDecodeError):
                current_content = None
        else:
            current_content = None

        if not currently_exists:
            # File is absent but should exist (the backup has its content).
            # Always surface as a restore — even when pre_content is empty,
            # "file absent" != "file exists but empty."
            added = len(target_content.splitlines()) if target_content else 0
            actions.append(_annotated({
                "path": canonical_path,
                "net_action": "restore",
                "diff_stats": {"added": added, "removed": 0},
            }))
            continue

        if current_content is not None and current_content == target_content:
            continue

        if current_content is None:
            diff_stats = {"added": 0, "removed": 0}
        else:
            # Sequence-match line-by-line to capture content changes within
            # equal-length files (e.g. "v3\n" -> "v0\n" is removed=1, added=1
            # rather than removed=0, added=0 from a naive count difference).
            a_lines = current_content.splitlines(keepends=True)
            b_lines = target_content.splitlines(keepends=True)
            matcher = difflib.SequenceMatcher(None, a_lines, b_lines)
            added = 0
            removed = 0
            for op, i1, i2, j1, j2 in matcher.get_opcodes():
                if op in ("insert", "replace"):
                    added += j2 - j1
                if op in ("delete", "replace"):
                    removed += i2 - i1
            diff_stats = {"added": added, "removed": removed}

        # Per-role detail for roles.json so the modal can render
        # "ROLE: <name> -- DELETE" instead of a bare line-count diff.
        # Manually-deleted-by-user roles (per role_audit.log.jsonl) are
        # excluded from the restore set so the revert respects manual
        # deletes -- both for display AND for the recomputed diff_stats.
        role_changes: list[dict] = []
        if canonical_path.lower().endswith("roles.json"):
            audit_log_path = os.path.join(
                os.path.dirname(canonical_path), "role_audit.log.jsonl",
            )
            filtered_target = _compute_filtered_roles_target(
                target_content or "", audit_log_path,
            )
            if filtered_target is not None:
                # Recompute diff_stats against the FILTERED target so the
                # line counts reflect what the revert will actually do
                # (the +N "restore" lines for user-deleted roles drop out).
                if current_content is not None:
                    a_lines2 = current_content.splitlines(keepends=True)
                    b_lines2 = filtered_target.splitlines(keepends=True)
                    matcher2 = difflib.SequenceMatcher(None, a_lines2, b_lines2)
                    added2 = 0
                    removed2 = 0
                    for op, i1, i2, j1, j2 in matcher2.get_opcodes():
                        if op in ("insert", "replace"):
                            added2 += j2 - j1
                        if op in ("delete", "replace"):
                            removed2 += i2 - i1
                    diff_stats = {"added": added2, "removed": removed2}
            role_changes = _extract_role_changes(
                target_content or "",
                current_content if current_content is not None else "",
                audit_log_path=audit_log_path,
            )

        entry = {
            "path": canonical_path,
            "net_action": "restore",
            "diff_stats": diff_stats,
        }
        if role_changes:
            entry["role_changes"] = role_changes
        actions.append(_annotated(entry))

    # Stable order: by canonical path, ascending. Stable sort is friendlier
    # to UI virtualization and to manual diff inspection during smoke tests.
    actions.sort(key=lambda a: a["path"])
    return actions


def _resolve_index_by_message_id(
    messages: list[dict], anchor_message_id: str
) -> int | None:
    """Return the raw chat-file array index whose ``id`` field matches
    ``anchor_message_id``, or ``None`` if no match is found.

    Mirrors the anchor-resolution pattern in ``fork_engine.create_fork``
    so frontend-sent persistent message ids always resolve against the
    full raw chat-file array regardless of any display-layer filtering
    applied on the client (e.g. the ide_event filter in history-poller.js).
    """
    for idx, msg in enumerate(messages):
        if isinstance(msg, dict) and msg.get("id") == anchor_message_id:
            return idx
    return None


def _anchor_timestamp_at_message(
    chat_file: str,
    chats_dir: str,
    at_message_index: int | None,
    *,
    messages: list[dict] | None = None,
) -> str | None:
    """ISO-8601 ``timestamp`` of ``chat[at_message_index]`` or None on miss.

    Spec Section 5.2 anchor for the ``affected_files`` filter. None means
    "cannot resolve" (bad index, missing field, missing chat) -- callers
    degrade to the unfiltered list (pre-correlation behavior).

    The optional ``messages`` parameter lets callers that have already
    loaded the chat file pass the list back in to avoid a second disk
    read. When ``messages`` is ``None`` the helper loads the file itself,
    preserving the prior call shape for the standalone-read path. Used
    by ``compute_revert_preview`` for the ``fork_and_rewind`` scope so the
    chat file is read exactly once per preview rather than once per
    consumer (anchor-resolution + discarded-summary).
    """
    if at_message_index is None or at_message_index < 0:
        return None
    if messages is None:
        messages = _read_chat_messages(chat_file, chats_dir)
    if not 0 <= at_message_index < len(messages):
        return None
    ts = messages[at_message_index].get("timestamp")
    return ts if isinstance(ts, str) and ts else None


# ===================================================================
# Public API: compute_revert_preview
# ===================================================================


def compute_revert_preview(
    *,
    scope: str,
    chat_file: str,
    session_id: str,
    chats_dir: str,
    card_op_id: str | None = None,
    at_message_index: int | None = None,
    anchor_message_id: str | None = None,
) -> dict:
    """Build a RevertPreviewResponse without mutating any state.

    Reads the EditLog and the chat file. Spec Section 5.1 governs the
    response shape. Variant 1 (scope="fork") sets affected_files=None per
    Section 7.12. Spec Section 5.2 (BINDING): for rewind / fork_and_rewind,
    ``affected_files`` is filtered to records with ``timestamp_iso`` at-or-
    after ``chat[at_message_index].timestamp`` (INCLUSIVE tie-break,
    parsed-datetime comparison; naive ISO-8601 strings are treated as UTC).
    Card scope uses ``card_op_id`` directly and is exempt from the filter.
    """
    revert_files = scope in ("rewind", "fork_and_rewind", "card")
    truncate_chat = scope in ("fork", "fork_and_rewind")

    # Single chat-file read for the whole preview. The ``fork_and_rewind``
    # scope previously read the chat file twice -- once inside
    # ``_anchor_timestamp_at_message`` for the anchor lookup and once at the
    # ``_summarize_discarded_messages`` call below. Loading the messages
    # eagerly when either consumer needs them and threading the list
    # through both sites collapses that to one read without changing the
    # observable preview shape. Other scopes also benefit: ``rewind`` /
    # ``fork`` each consult exactly one consumer, so the eager load is
    # equivalent to the lazy load they did before; ``card`` skips the
    # load entirely because neither consumer fires.
    needs_chat_read = (revert_files and scope != "card") or truncate_chat
    messages: list[dict] = (
        _read_chat_messages(chat_file, chats_dir) if needs_chat_read else []
    )

    # BUG-3-prime: resolve persistent message id to raw array index.
    # anchor_message_id is filter-independent; at_message_index from the
    # frontend reflects the filtered DOM position and diverges when
    # ide_event rows are interleaved. Prefer id-based resolution over
    # the body's at_message_index when both are present.
    if anchor_message_id and messages:
        resolved = _resolve_index_by_message_id(messages, anchor_message_id)
        if resolved is not None:
            at_message_index = resolved

    affected_files: list[dict] | None = None
    if revert_files:
        if scope == "card":
            # Per-card revert is single-record by construction; collation is a
            # no-op but applied uniformly so all four scopes share one shape.
            record = _find_record_by_id(session_id, card_op_id or "")
            in_window_records = [record] if record else []
        else:
            anchor_ts = _anchor_timestamp_at_message(
                chat_file, chats_dir, at_message_index, messages=messages,
            )
            in_window_records = _affected_files_for_session(
                session_id, min_timestamp_iso=anchor_ts,
            )
        affected_files = _collate_records_to_file_actions(in_window_records)

    affected_messages: dict | None = None
    if truncate_chat:
        affected_messages = _summarize_discarded_messages(
            messages, at_message_index if at_message_index is not None else -1
        )

    # non_revertable: bash side effects in range -- informational only.
    # Sprint 12 Wave 1A emits an empty list for shape stability; populated
    # by a later slice when the chat-side bash record carries a structured
    # form.
    #
    # S6c: revert_count / keep_count summarize the will_skip annotation for the
    # preview header ("Will revert N, keep M"). A None affected_files (fork
    # scope) yields zero/zero.
    revert_count = sum(1 for e in (affected_files or []) if not e.get("will_skip"))
    keep_count = sum(1 for e in (affected_files or []) if e.get("will_skip"))
    return {
        "affected_files": affected_files,
        "affected_messages": affected_messages,
        "non_revertable": [],
        "estimated_atomicity": "atomic",
        "revert_count": revert_count,
        "keep_count": keep_count,
    }
