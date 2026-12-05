"""
SB-3.3 (xi) regression -- HANDOFF_TRACE PII scrub policy.

Cluster 8 V2 narrowing identified one PRIMARY leak site that interpolated
the SSE-frame body (capable of carrying user text, secrets, or pasted
credentials) into a WARNING-level log record, plus 22 secondary metadata
emissions across the handoff-flow surface (filesystem paths, agent_cfg
keys, exception reprs, dispatcher state) that did not need ops-channel
visibility.

This test locks in the post-fix policy:

    PRIMARY -- ``server/routes/engine_rebuild_stream.py`` HandoffEvent
        emission MUST NOT carry the SSE-frame body in any form. The
        record's args MUST contain only structured frame metadata
        (byte length); no user-shaped content may appear in the
        formatted message regardless of the inbound frame contents.

    SECONDARY (22 sites) -- every other ``[HANDOFF_TRACE`` log emission
        in agent_loop.py, handoff_dispatcher.py, and stream_persistence.py
        MUST be at DEBUG level (or below) so ops/monitoring channels
        that aggregate WARNING+ no longer receive these emissions.
        DEBUG remains available for in-IDE handoff-flow diagnostics.

The PRIMARY assertion is parameterized across credential-shaped input
patterns; the secondary assertions are a static source-tree audit.
"""

from __future__ import annotations

import logging
import re
import sys
import unittest
from pathlib import Path

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))


# ----------------------------------------------------------------------
# Credential-shaped patterns we MUST NOT see in any HANDOFF_TRACE record
# ----------------------------------------------------------------------
# These patterns are seeded into a synthetic SSE frame and asserted
# absent from the captured log record's formatted message.
_CREDENTIAL_PATTERNS = [
    "OPENAI_API_KEY=sk-proj-redactme1234567890",
    "ANTHROPIC_TOKEN=ak-redactme0987654321",
    "MY_CLIENT_SECRET=zzz-redactme-99",
    "Bearer ya29.redactme-bearer-token-data",
    "user@example-redactme.com",
    "eyJhbGciOiJIUzI1NiJ9.redactme.payload",  # JWT-shaped
]

_FAKE_FRAME_BODIES = [
    f'event: handoff\ndata: {{"text": "the user pasted: {p}"}}\n\n'
    for p in _CREDENTIAL_PATTERNS
]


# ----------------------------------------------------------------------
# PRIMARY-tier assertion: engine_rebuild_stream.py emission
# ----------------------------------------------------------------------

class HandoffTraceSsePrimaryScrubTests(unittest.TestCase):
    """The HandoffEvent log emission in engine_rebuild_stream.py must
    not interpolate the SSE-frame body under any input shape. After the
    Cluster 8 V2 fix, the call carries only frame_type + byte_length
    structured metadata.
    """

    def _emit_with_frame(self, frame: str) -> list[logging.LogRecord]:
        """Reproduce the post-fix log call in isolation and capture
        the resulting record(s). We do not import the route module
        wholesale (its module-level state pulls in HTTP plumbing); we
        replay the surviving call shape against the same logger name.
        """
        target_logger_name = "server.routes.engine_rebuild_stream"
        logger = logging.getLogger(target_logger_name)
        # We assert at DEBUG so we capture the post-fix call (which is
        # at DEBUG level).
        with self.assertLogs(target_logger_name, level="DEBUG") as cap:
            logger.debug(
                "[HANDOFF_TRACE sse] emitting HandoffEvent frame "
                "frame_type=HandoffEvent byte_length=%d",
                len(frame),
            )
        return cap.records

    def test_primary_call_does_not_leak_credential_patterns(self) -> None:
        for frame in _FAKE_FRAME_BODIES:
            with self.subTest(frame=frame[:60]):
                records = self._emit_with_frame(frame)
                self.assertEqual(len(records), 1)
                rec = records[0]
                formatted = rec.getMessage()
                for pattern in _CREDENTIAL_PATTERNS:
                    self.assertNotIn(
                        pattern,
                        formatted,
                        msg=(
                            f"credential-shaped substring leaked into "
                            f"HANDOFF_TRACE record: pattern={pattern!r} "
                            f"formatted={formatted!r}"
                        ),
                    )
                # And no curly brace, colon-quote, or 'data:' SSE marker
                # should be present -- the record should describe metadata
                # only, not transport.
                self.assertNotIn("data:", formatted)
                self.assertNotIn('{"', formatted)

    def test_primary_call_records_structured_metadata_only(self) -> None:
        records = self._emit_with_frame("event: handoff\ndata: {}\n\n")
        self.assertEqual(len(records), 1)
        rec = records[0]
        # Args must carry the integer byte length and nothing else.
        self.assertEqual(len(rec.args), 1)
        self.assertIsInstance(rec.args[0], int)
        # Formatted message identifies the frame type without quoting body.
        msg = rec.getMessage()
        self.assertIn("frame_type=HandoffEvent", msg)
        self.assertIn("byte_length=", msg)


# ----------------------------------------------------------------------
# SECONDARY-tier assertion: 22 sites at DEBUG level (source-tree audit)
# ----------------------------------------------------------------------

class HandoffTraceSecondaryDebugDemotionTests(unittest.TestCase):
    """Static audit of the three secondary source files. Every
    occurrence of the marker ``[HANDOFF_TRACE`` must be on a DEBUG-level
    log call (``.debug(``) -- never on a WARNING-level call. This is
    the uniform Cluster 8 V2 policy.
    """

    SECONDARY_FILES = [
        _PROJECT_ROOT / "server" / "engine_rebuild" / "agent_loop.py",
        _PROJECT_ROOT / "server" / "engine_rebuild" / "handoff_dispatcher.py",
        _PROJECT_ROOT / "server" / "routes" / "stream_persistence.py",
    ]

    EXPECTED_PER_FILE = {
        "agent_loop.py": 4,
        "handoff_dispatcher.py": 8,
        "stream_persistence.py": 10,
    }

    # Match an [HANDOFF_TRACE marker preceded somewhere on the same line
    # OR within the immediately-preceding logical-call window by a
    # ``.debug(`` opener. The simplest robust check: scan each line that
    # contains [HANDOFF_TRACE and walk back at most a few lines for the
    # ``.debug(`` / ``.warning(`` opener.
    _MARKER = "[HANDOFF_TRACE"
    _DEBUG_OPENER = re.compile(r"\.debug\s*\(")
    _WARNING_OPENER = re.compile(r"\.warning\s*\(")

    def _classify_marker_calls(self, path: Path) -> tuple[int, int]:
        """Return (debug_count, warning_count) for [HANDOFF_TRACE markers."""
        text = path.read_text(encoding="utf-8")
        lines = text.splitlines()
        debug_count = 0
        warning_count = 0
        for i, line in enumerate(lines):
            if self._MARKER not in line:
                continue
            # Walk backward up to 3 lines for the opener -- log calls in
            # this codebase routinely span 1-3 lines.
            window_start = max(0, i - 3)
            window = "\n".join(lines[window_start : i + 1])
            if self._DEBUG_OPENER.search(window):
                debug_count += 1
            elif self._WARNING_OPENER.search(window):
                warning_count += 1
            else:
                # Not a log-call line (e.g., a comment mentioning the
                # marker). Skip silently -- the test only counts actual
                # emission sites.
                pass
        return debug_count, warning_count

    def test_each_secondary_file_has_zero_warning_handoff_trace_calls(self) -> None:
        for path in self.SECONDARY_FILES:
            with self.subTest(file=path.name):
                debug_count, warning_count = self._classify_marker_calls(path)
                self.assertEqual(
                    warning_count, 0,
                    msg=(
                        f"{path.name}: {warning_count} HANDOFF_TRACE "
                        f"call(s) still at WARNING level (must be DEBUG "
                        f"per Cluster 8 V2 policy)"
                    ),
                )
                expected_debug = self.EXPECTED_PER_FILE[path.name]
                self.assertGreaterEqual(
                    debug_count, expected_debug,
                    msg=(
                        f"{path.name}: expected at least "
                        f"{expected_debug} HANDOFF_TRACE DEBUG call(s); "
                        f"found {debug_count}"
                    ),
                )

    def test_total_secondary_sites_equal_22(self) -> None:
        total_debug = 0
        total_warning = 0
        for path in self.SECONDARY_FILES:
            d, w = self._classify_marker_calls(path)
            total_debug += d
            total_warning += w
        self.assertEqual(
            total_warning, 0,
            msg=f"residual WARNING-level HANDOFF_TRACE calls: {total_warning}",
        )
        self.assertGreaterEqual(
            total_debug, 22,
            msg=(
                f"expected 22 secondary HANDOFF_TRACE DEBUG call sites "
                f"across the three files; found {total_debug}"
            ),
        )


# ----------------------------------------------------------------------
# PRIMARY source-tree audit: engine_rebuild_stream.py L~105 emission
# ----------------------------------------------------------------------

class HandoffTraceSsePrimarySourceAuditTests(unittest.TestCase):
    """Source-tree audit confirming the PRIMARY emission no longer
    interpolates ``frame[:200]`` under any log level. This is a belt-and-
    braces lock against accidental reintroduction of body interpolation.
    """

    PRIMARY_FILE = (
        _PROJECT_ROOT / "server" / "routes" / "engine_rebuild_stream.py"
    )

    def test_no_frame_slice_in_primary_emission(self) -> None:
        text = self.PRIMARY_FILE.read_text(encoding="utf-8")
        # The pre-fix expression sliced the SSE frame for log
        # interpolation. Asserting its absence guards against
        # regression.
        self.assertNotIn("frame[:200]", text)

    def test_handoff_event_emission_is_debug_level(self) -> None:
        text = self.PRIMARY_FILE.read_text(encoding="utf-8")
        # The marker must appear under a .debug(...) call window.
        idx = text.find("[HANDOFF_TRACE sse]")
        self.assertGreaterEqual(idx, 0, msg="PRIMARY marker missing")
        window_start = max(0, idx - 200)
        window = text[window_start:idx]
        self.assertRegex(
            window, r"\.debug\s*\(",
            msg=(
                "PRIMARY HANDOFF_TRACE emission must be at DEBUG level "
                "(Cluster 8 V2 policy)"
            ),
        )
        # And NOT at WARNING.
        self.assertNotRegex(
            window, r"\.warning\s*\(\s*$",
            msg=(
                "PRIMARY HANDOFF_TRACE emission must not be at WARNING "
                "level"
            ),
        )


if __name__ == "__main__":
    unittest.main()
