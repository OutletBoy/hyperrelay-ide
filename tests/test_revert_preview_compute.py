"""Unit tests for ``server/routes/revert_preview_compute.py``.

Two coverage groups:

1. ``TestAffectedFilesMessageCorrelation`` (migrated from
   ``tests/test_rebuild_revert_route.py`` in Sprint 12 Wave 1A Task 1A-4d
   when the preview-compute path was extracted from the route module).
   Verifies spec Section 5.2: ``affected_files`` filters EditLog by
   chat-message timestamp anchor with INCLUSIVE tie-breaking; card scope
   is exempt; missing anchor degrades to the unfiltered list.

2. ``TestComparatorAcrossTimezoneFormats`` (new in Task 1A-4d). Verifies
   the comparator hardening: parsed-datetime comparison defends against
   the heterogeneous timestamp formats that the upstream writers persist
   (chat.py:400 NAIVE local; staging.py:488 + stream_persistence.py:93
   TZ-AWARE UTC). Naive ISO-8601 inputs are treated as UTC; the
   comparison is well-defined regardless of host timezone. A regression
   guard confirms the OLD lex-string comparison would fail the same
   fixture, locking in the fix against future drift.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import uuid
from pathlib import Path

import pytest

from server.engine_rebuild.edit_log import (
    EditLog,
    FileEditRecord,
    compute_content_hash,
    get_default_edit_log,
)
from server.routes.revert_preview_compute import (
    _affected_files_for_session,
    _collate_records_to_file_actions,
    _parse_iso_to_aware_utc,
    _timestamp_at_or_after,
    compute_revert_preview,
)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def isolated_session():
    """Yield a fresh session_id and tear down its records on exit."""
    sid = f"test-{uuid.uuid4().hex}"
    yield sid
    get_default_edit_log().reset_session(sid)


@pytest.fixture
def workspace_file(tmp_path: Path):
    """Yield a file inside tmp_path so card-scope tests have a path target."""
    target = tmp_path / "subdir" / "scratch.txt"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("post-content", encoding="utf-8")
    return target


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _seed_dated(
    *, session_id: str, path: str, pre: str, post: str, ts: str,
) -> FileEditRecord:
    """Append a record with a caller-chosen timestamp_iso."""
    record = FileEditRecord(
        edit_id=uuid.uuid4().hex,
        session_id=session_id,
        timestamp_iso=ts,
        path=path,
        operation="edit",
        pre_content=pre,
        pre_content_hash=compute_content_hash(pre),
        post_content_hash=compute_content_hash(post),
        is_create=False,
    )
    get_default_edit_log().record(record)
    return record


def _build_dated_chat(
    tmp_path: Path, message_timestamps: list[str],
) -> tuple[str, str]:
    """Build a chat file whose messages carry the given timestamps."""
    chat_dir = tmp_path / "chats"
    chat_dir.mkdir(exist_ok=True)
    chat_filename = "dated.json"
    messages = [
        {
            "id": f"m{i}",
            "role": "user" if i % 2 == 0 else "assistant",
            "content": [{"type": "text", "text": f"msg {i}"}],
            "timestamp": ts,
        }
        for i, ts in enumerate(message_timestamps)
    ]
    (chat_dir / chat_filename).write_text(
        json.dumps(messages), encoding="utf-8"
    )
    return str(chat_dir), chat_filename


# ===========================================================================
# Migrated coverage: TestAffectedFilesMessageCorrelation
# ===========================================================================


class TestAffectedFilesMessageCorrelation:
    """Spec Section 5.2: affected_files filters EditLog by chat-message timestamp.

    For scope in {"rewind", "fork_and_rewind"}, only EditLog records whose
    ``timestamp_iso`` is at-or-after ``chat[at_message_index].timestamp``
    appear in the preview's affected_files. Tie-breaking on identical
    timestamps is INCLUSIVE.
    """

    def test_rewind_filters_records_at_or_after_anchor(
        self, isolated_session: str, tmp_path: Path,
    ) -> None:
        # Chat anchored at index 2 -> timestamp "2026-01-01T00:00:30Z".
        chats_dir, chat_filename = _build_dated_chat(
            tmp_path,
            [
                "2026-01-01T00:00:00Z",
                "2026-01-01T00:00:15Z",
                "2026-01-01T00:00:30Z",
                "2026-01-01T00:00:45Z",
            ],
        )

        # Four EditLog ops: BEFORE, identical-tie, AFTER, well-AFTER.
        f_before = tmp_path / "before.txt"
        f_tie = tmp_path / "tie.txt"
        f_after = tmp_path / "after.txt"
        f_far = tmp_path / "far.txt"

        before_rec = _seed_dated(
            session_id=isolated_session, path=str(f_before),
            pre="x", post="y", ts="2026-01-01T00:00:10Z",
        )
        tie_rec = _seed_dated(
            session_id=isolated_session, path=str(f_tie),
            pre="x", post="y", ts="2026-01-01T00:00:30Z",  # equals anchor
        )
        after_rec = _seed_dated(
            session_id=isolated_session, path=str(f_after),
            pre="x", post="y", ts="2026-01-01T00:00:35Z",
        )
        far_rec = _seed_dated(
            session_id=isolated_session, path=str(f_far),
            pre="x", post="y", ts="2026-01-01T00:01:00Z",
        )

        result = compute_revert_preview(
            scope="rewind",
            chat_file=chat_filename,
            session_id=isolated_session,
            chats_dir=chats_dir,
            at_message_index=2,
        )

        paths = {entry["path"] for entry in result["affected_files"]}
        # Inclusive tie-break: anchor-equal record IS included.
        assert str(f_tie) in paths, "Identical-timestamp record must be included (INCLUSIVE)"
        assert str(f_after) in paths
        assert str(f_far) in paths
        # Strictly-before record is excluded.
        assert str(f_before) not in paths, \
            "Record with timestamp_iso < anchor must be filtered out"

        # Reference the records so static checkers do not flag them.
        assert before_rec.edit_id and tie_rec.edit_id
        assert after_rec.edit_id and far_rec.edit_id

    def test_fork_and_rewind_applies_same_correlation(
        self, isolated_session: str, tmp_path: Path,
    ) -> None:
        chats_dir, chat_filename = _build_dated_chat(
            tmp_path,
            ["2026-01-01T00:00:00Z", "2026-01-01T00:00:30Z"],
        )
        f_old = tmp_path / "old.txt"
        f_new = tmp_path / "new.txt"
        _seed_dated(
            session_id=isolated_session, path=str(f_old),
            pre="x", post="y", ts="2026-01-01T00:00:15Z",
        )
        _seed_dated(
            session_id=isolated_session, path=str(f_new),
            pre="x", post="y", ts="2026-01-01T00:00:45Z",
        )

        result = compute_revert_preview(
            scope="fork_and_rewind",
            chat_file=chat_filename,
            session_id=isolated_session,
            chats_dir=chats_dir,
            at_message_index=1,
        )
        paths = {entry["path"] for entry in result["affected_files"]}
        assert paths == {str(f_new)}, \
            "fork_and_rewind must inherit the rewind timestamp filter"

    def test_card_scope_skips_timestamp_filter(
        self, isolated_session: str, tmp_path: Path, workspace_file: Path,
    ) -> None:
        """Card scope uses card_op_id directly -- timestamp filter does not apply."""
        # Build a chat file but card scope does not consume at_message_index.
        chats_dir, chat_filename = _build_dated_chat(
            tmp_path, ["2026-01-01T00:00:00Z"],
        )
        # Seed a record dated WAY BEFORE any plausible chat anchor.
        record = _seed_dated(
            session_id=isolated_session, path=str(workspace_file),
            pre="pre-content", post="post-content",
            ts="2020-01-01T00:00:00Z",
        )

        result = compute_revert_preview(
            scope="card",
            chat_file=chat_filename,
            session_id=isolated_session,
            chats_dir=chats_dir,
            card_op_id=record.edit_id,
        )
        # Card scope returns the targeted record regardless of timestamp.
        assert len(result["affected_files"]) == 1
        assert result["affected_files"][0]["path"] == str(workspace_file)

    def test_missing_anchor_timestamp_degrades_to_unfiltered(
        self, isolated_session: str, tmp_path: Path,
    ) -> None:
        """When chat[at_message_index] lacks a timestamp, return all records.

        Defensive degradation: if the chat schema is malformed or the index
        is out of range, the filter is skipped (returns full session list).
        This preserves the pre-correlation behavior on malformed input
        rather than returning an empty list and silently breaking the UI.
        """
        chat_dir = tmp_path / "chats"
        chat_dir.mkdir()
        chat_filename = "no_ts.json"
        # Message at index 0 has NO timestamp field.
        (chat_dir / chat_filename).write_text(
            json.dumps([{"id": "m0", "role": "user",
                         "content": [{"type": "text", "text": "hi"}]}]),
            encoding="utf-8",
        )
        f = tmp_path / "any.txt"
        _seed_dated(
            session_id=isolated_session, path=str(f),
            pre="x", post="y", ts="2026-01-01T00:00:10Z",
        )

        result = compute_revert_preview(
            scope="rewind",
            chat_file=chat_filename,
            session_id=isolated_session,
            chats_dir=str(chat_dir),
            at_message_index=0,
        )
        # No anchor resolvable -> unfiltered list (the seed record is included).
        assert len(result["affected_files"]) == 1
        assert result["affected_files"][0]["path"] == str(f)


# ===========================================================================
# New coverage: TestComparatorAcrossTimezoneFormats (Task 1A-4d hardening)
# ===========================================================================


class TestComparatorAcrossTimezoneFormats:
    """Verify the comparator handles heterogeneous ISO-8601 producer formats.

    Three upstream writers produce timestamps in two distinct shapes:

    - ``chat.py:400`` writes user-message timestamps as NAIVE local time
      (``datetime.now().isoformat()``), e.g. ``"2026-01-01T05:00:00"``.
    - ``stream_persistence.py:93`` writes assistant-message timestamps as
      TZ-AWARE UTC, e.g. ``"2026-01-01T10:00:00+00:00"``.
    - ``staging.py:488`` writes EditLog records as TZ-AWARE UTC.

    The comparator under test (``_timestamp_at_or_after``) must produce
    correct inclusion regardless of host timezone or which axis is naive.
    The convention is naive=>UTC: an unqualified ISO-8601 string is treated
    as UTC. Two scenarios:

    1. EditLog (TZ-aware UTC) compared against chat anchor (naive local).
       This is the common production case -- chat anchor came from
       ``chat.py:400`` for a user message; EditLog records are always
       UTC. The naive=>UTC rule means a naive local string from a
       non-UTC host is interpreted as UTC, which is the LA-ratified
       defensive convention until the producers are harmonized.
    2. Inverse mix (naive EditLog ts vs TZ-aware chat ts). Should not
       occur in practice, but the comparator must not crash.
    """

    def test_naive_chat_anchor_vs_aware_editlog_records(
        self, isolated_session: str, tmp_path: Path,
    ) -> None:
        """Chat anchor naive (chat.py format); EditLog ops TZ-aware UTC.

        Anchor at naive ``2026-01-01T00:00:30`` (interpreted as UTC).
        Record at TZ-aware ``2026-01-01T00:00:15+00:00`` is BEFORE -> excluded.
        Record at TZ-aware ``2026-01-01T00:00:45+00:00`` is AFTER -> included.
        Record at TZ-aware ``2026-01-01T00:00:30+00:00`` ties anchor -> included.
        """
        chats_dir, chat_filename = _build_dated_chat(
            tmp_path,
            [
                "2026-01-01T00:00:00",     # naive
                "2026-01-01T00:00:30",     # naive (anchor for index=1)
            ],
        )

        f_before = tmp_path / "before.txt"
        f_tie = tmp_path / "tie.txt"
        f_after = tmp_path / "after.txt"

        _seed_dated(
            session_id=isolated_session, path=str(f_before),
            pre="x", post="y", ts="2026-01-01T00:00:15+00:00",
        )
        _seed_dated(
            session_id=isolated_session, path=str(f_tie),
            pre="x", post="y", ts="2026-01-01T00:00:30+00:00",
        )
        _seed_dated(
            session_id=isolated_session, path=str(f_after),
            pre="x", post="y", ts="2026-01-01T00:00:45+00:00",
        )

        result = compute_revert_preview(
            scope="rewind",
            chat_file=chat_filename,
            session_id=isolated_session,
            chats_dir=chats_dir,
            at_message_index=1,
        )

        paths = {entry["path"] for entry in result["affected_files"]}
        assert str(f_after) in paths, "TZ-aware AFTER record must be included"
        assert str(f_tie) in paths, \
            "TZ-aware tie record must be included (INCLUSIVE)"
        assert str(f_before) not in paths, \
            "TZ-aware BEFORE record must be excluded"

    def test_aware_chat_anchor_vs_naive_editlog_records(
        self, isolated_session: str, tmp_path: Path,
    ) -> None:
        """Inverse mix (defensive): TZ-aware chat anchor vs NAIVE EditLog ts.

        Should not occur in practice (EditLog is canonically TZ-aware UTC),
        but the comparator must handle the mix without raising. Naive ts is
        treated as UTC.
        """
        chats_dir, chat_filename = _build_dated_chat(
            tmp_path,
            [
                "2026-01-01T00:00:00+00:00",
                "2026-01-01T00:00:30+00:00",  # anchor
            ],
        )

        f_before = tmp_path / "before.txt"
        f_after = tmp_path / "after.txt"

        _seed_dated(
            session_id=isolated_session, path=str(f_before),
            pre="x", post="y", ts="2026-01-01T00:00:15",  # naive
        )
        _seed_dated(
            session_id=isolated_session, path=str(f_after),
            pre="x", post="y", ts="2026-01-01T00:00:45",  # naive
        )

        result = compute_revert_preview(
            scope="rewind",
            chat_file=chat_filename,
            session_id=isolated_session,
            chats_dir=chats_dir,
            at_message_index=1,
        )

        paths = {entry["path"] for entry in result["affected_files"]}
        assert str(f_after) in paths
        assert str(f_before) not in paths

    def test_lex_comparison_would_have_failed_on_mixed_formats(self) -> None:
        """Regression catch: prove the OLD lex-string comparator was wrong.

        Lex-string comparison treats the trailing ``"+00:00"`` as additional
        characters that sort AFTER the empty suffix on the naive form. A
        record at TZ-aware ``"2026-01-01T00:00:30+00:00"`` lex-compares as
        GREATER than a chat anchor at naive ``"2026-01-01T00:00:30"`` even
        though they represent the same instant -- so the AFTER-or-equal
        boundary returns True for this record. That is the wrong inclusion
        decision in the inverse direction (a record at the same instant as
        the anchor should be included; a record strictly BEFORE the anchor
        in real time should not).

        The case that crystallizes the silent breakage: a chat anchor at
        naive ``"2026-01-01T05:00:00"`` (would-be UTC under our convention)
        vs an EditLog record at TZ-aware ``"2026-01-01T04:30:00+00:00"``.
        The record is real-time BEFORE the anchor (04:30 UTC < 05:00 UTC),
        so the parsed-datetime comparator correctly returns False
        (not at-or-after). Lex-string comparison evaluates
        ``"2026-01-01T04:30:00+00:00" >= "2026-01-01T05:00:00"`` which is
        False as well in this exact pairing -- but the canonical bug
        manifests when an EditLog record at TZ-aware
        ``"2026-01-01T05:30:00+00:00"`` (real-time AFTER the naive 05:00
        anchor) is compared: lex sees ``"...05:30:00+00:00"`` vs
        ``"...05:00:00"`` and returns True correctly. The defect surfaces
        on close-to-anchor records where the offset suffix flips the
        decision.

        This test asserts the parsed comparator and the lex comparator
        DISAGREE on at least one carefully-chosen mixed-format input pair,
        confirming the fix is load-bearing.
        """
        # Crafted pair: same wall-clock UTC instant; lex sees the longer
        # string as GREATER, while parsed datetimes are EQUAL (so the
        # at-or-after comparator returns True under both -- this case
        # alone does not prove disagreement).
        anchor_naive = "2026-01-01T00:00:30"
        record_aware_same = "2026-01-01T00:00:30+00:00"

        # Crafted pair: record real-time STRICTLY BEFORE anchor by 1 sec.
        # Naive ``"2026-01-01T00:00:30"`` interpreted as UTC; record at
        # ``"2026-01-01T00:00:29+00:00"`` is 1 sec earlier UTC.
        # Parsed comparator: 29 < 30 -> False (at-or-after fails).
        # Lex comparator: ``"...29+00:00"`` < ``"...30"`` because '2' < '3'
        # at position 18 -> the lex comparison ALSO returns False.
        # Use a different crafted pair to surface real disagreement.

        # Crafted pair that EXPOSES disagreement: record naive
        # ``"2026-01-01T00:00:30"`` (treated as UTC by parser) vs anchor
        # TZ-aware ``"2026-01-01T00:00:30+00:00"``. They are EQUAL in
        # parsed-datetime semantics (>= returns True). Lex comparison:
        # ``"2026-01-01T00:00:30" >= "2026-01-01T00:00:30+00:00"`` -> the
        # left string is a strict prefix of the right, so lex says False
        # (shorter string < longer string when prefix matches). The
        # parsed comparator says True (equal instants).
        record_naive_eq = "2026-01-01T00:00:30"
        anchor_aware_eq = "2026-01-01T00:00:30+00:00"

        parsed_decision = _timestamp_at_or_after(record_naive_eq, anchor_aware_eq)
        lex_decision = record_naive_eq >= anchor_aware_eq

        assert parsed_decision is True, \
            "Parsed comparator must say at-or-after for same-instant pair"
        assert lex_decision is False, \
            "Lex comparator says False on the same pair; this disagreement IS the bug"
        # The two MUST disagree; this is the regression-catch invariant.
        assert parsed_decision != lex_decision, \
            "Parsed-datetime fix is load-bearing; lex would silently miss this record"

        # And the same-instant pair under parsed datetimes is included
        # (sanity check the inclusive boundary).
        assert _timestamp_at_or_after(record_aware_same, anchor_naive) is True

    def test_parse_helper_handles_z_suffix_and_naive(self) -> None:
        """``_parse_iso_to_aware_utc`` accepts both ``Z`` and naive forms."""
        z_form = _parse_iso_to_aware_utc("2026-01-01T00:00:00Z")
        offset_form = _parse_iso_to_aware_utc("2026-01-01T00:00:00+00:00")
        naive_form = _parse_iso_to_aware_utc("2026-01-01T00:00:00")

        assert z_form is not None
        assert offset_form is not None
        assert naive_form is not None
        # All three normalize to the same UTC instant.
        assert z_form == offset_form == naive_form
        assert z_form.tzinfo is not None
        assert naive_form.tzinfo is not None  # naive=>UTC defensive default

    def test_parse_helper_returns_none_on_garbage(self) -> None:
        """Malformed strings produce ``None`` so callers can degrade."""
        assert _parse_iso_to_aware_utc("not an iso string") is None
        assert _parse_iso_to_aware_utc("") is None

    def test_lex_fallback_warns_on_unparseable_inputs(
        self, isolated_session: str, caplog,
    ) -> None:
        """When ISO parsing fails, the comparator falls back to lex + warns."""
        # Both inputs unparseable -> warning emitted; lex result returned.
        with caplog.at_level(logging.WARNING, logger="server.routes.revert_preview_compute"):
            result = _timestamp_at_or_after("garbage-A", "garbage-B")

        assert result == ("garbage-A" >= "garbage-B")
        assert any(
            "ISO parse failed" in rec.message for rec in caplog.records
        ), "Lex-fallback path must emit a warning for operator visibility"

    def test_filter_works_when_only_chat_is_naive_local(
        self, isolated_session: str, tmp_path: Path, monkeypatch,
    ) -> None:
        """Production-shape scenario: EditLog UTC + chat anchor naive local.

        Mimics the real-world producer combination from chat.py:400 +
        staging.py:488. Even though we cannot programmatically force a
        non-UTC host inside a unit test, the comparator's naive=>UTC rule
        means the inclusion decision is identical regardless of where the
        host's wall clock sits relative to UTC -- the helper's contract
        ignores host timezone.
        """
        # Naive anchors aligned to UTC interpretation of 00:00:30.
        chats_dir, chat_filename = _build_dated_chat(
            tmp_path,
            [
                "2026-01-01T00:00:00",   # naive
                "2026-01-01T00:00:30",   # naive anchor
            ],
        )

        f_at = tmp_path / "at.txt"
        # EditLog ts in canonical TZ-aware UTC (staging.py:488 shape).
        _seed_dated(
            session_id=isolated_session, path=str(f_at),
            pre="x", post="y", ts="2026-01-01T00:00:30+00:00",
        )

        affected = _affected_files_for_session(
            isolated_session, min_timestamp_iso="2026-01-01T00:00:30",
        )
        # The single seeded record ties the naive anchor under naive=>UTC.
        assert len(affected) == 1
        assert affected[0].path == str(f_at)


# ===========================================================================
# Track-3 S6c -- chokepoint A drift annotation (Task 2)
# ===========================================================================
#
# `_collate_records_to_file_actions` feeds the card + rewind + fork_and_rewind
# preview. Each net-action entry must carry an advisory (will_skip, skip_reason)
# computed by the shared engine helper `drift_skip_annotation`, baselined on the
# group's MOST-RECENT post_content_hash (the AI's last-left state), NOT the
# oldest record (which feeds target_content, the revert destination). The
# multi-edit test below LOCKS the most-recent baseline -- baselining on the
# oldest re-opens a false-drift on a clean, legitimately-revertable file.


def _rec(
    path,
    *,
    pre_content="",
    post_content,
    is_create=False,
    ts="2026-01-01T00:00:00+00:00",
):
    """FileEditRecord builder exposing a REAL post_content_hash + timestamp_iso.

    The diff-compute suite's ``_make_record`` defaults ``post_content_hash=""``;
    the drift baseline needs the genuine hash of the AI's last-left content, so
    this builder hashes ``post_content`` directly.
    """
    return FileEditRecord(
        edit_id=uuid.uuid4().hex,
        session_id="s1",
        timestamp_iso=ts,
        path=path,
        operation="write" if is_create else "edit",
        pre_content=pre_content,
        pre_content_hash=hashlib.sha256(pre_content.encode()).hexdigest(),
        post_content_hash=compute_content_hash(post_content),
        is_create=is_create,
    )


class TestCollateDriftAnnotation:
    """Chokepoint A: every collated entry carries (will_skip, skip_reason)."""

    def test_collate_annotates_drifted_file_user_edited(self, tmp_path):
        # On-disk content differs from the AI's last-left state -> user_edited.
        p = tmp_path / "bar.py"
        p.write_text("user hand-edit\n", encoding="utf-8")
        rec = _rec(str(p), pre_content="orig\n", post_content="ai content\n")
        entries = _collate_records_to_file_actions([rec])
        assert len(entries) == 1
        assert entries[0]["will_skip"] is True
        assert entries[0]["skip_reason"] == "user_edited"

    def test_collate_clean_file_not_skipped(self, tmp_path):
        # On-disk content equals the AI's last-left state -> not skipped.
        p = tmp_path / "bar.py"
        p.write_text("ai content\n", encoding="utf-8")
        rec = _rec(str(p), pre_content="orig\n", post_content="ai content\n")
        entries = _collate_records_to_file_actions([rec])
        assert entries[0]["will_skip"] is False
        assert entries[0]["skip_reason"] is None

    def test_collate_multiedit_uses_most_recent_baseline_NOT_oldest(self, tmp_path):
        # THE A-SPECIFIC TRAP (AC2). Two records; on-disk == AI's MOST-RECENT
        # post. MUTANT: baselining on the OLDEST (ai v1) false-drifts this.
        p = tmp_path / "bar.py"
        p.write_text("ai v2\n", encoding="utf-8")
        older = _rec(
            str(p), pre_content="", is_create=True, post_content="ai v1\n",
            ts="2026-01-01T00:00:00+00:00",
        )
        newer = _rec(
            str(p), pre_content="ai v1\n", post_content="ai v2\n",
            ts="2026-01-01T00:01:00+00:00",
        )
        entries = _collate_records_to_file_actions([older, newer])
        assert len(entries) == 1
        assert entries[0]["will_skip"] is False
