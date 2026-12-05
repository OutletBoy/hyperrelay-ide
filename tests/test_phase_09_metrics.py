"""
Phase 9 Verification Tests — Observability & Metrics

Tests the metrics logger module (JSONL sink, rotation, pruning),
TurnMetricsCollector (tool normalization, TTFT, metric building),
and integration of the full pipeline.

All tests run offline — no network calls or API keys required.
"""

import json
import os
import shutil
import tempfile
import time
import unittest
from pathlib import Path

from server.engine.metrics_logger import (
    MAX_LINES_PER_FILE,
    MAX_REPEATED_EXAMPLES,
    REPETITION_THRESHOLD,
    TurnMetricsCollector,
    _count_lines,
    _normalize_tool_key,
    _prune_old_metrics,
    _rotate_if_needed,
    append_turn_metrics,
)


# ════════════════════════════════════════════════════════════════════════════
# Test: Tool Key Normalization
# ════════════════════════════════════════════════════════════════════════════


class TestToolKeyNormalization(unittest.TestCase):
    """Test tool call normalization rules for repetition detection."""

    def test_read_file_normalized(self):
        key = _normalize_tool_key("read_file", {"path": "src/main.py"})
        self.assertEqual(key, "read_file:src/main.py")

    def test_write_file_normalized(self):
        key = _normalize_tool_key("write_file", {"path": "out.txt"})
        self.assertEqual(key, "write_file:out.txt")

    def test_patch_file_normalized(self):
        key = _normalize_tool_key("patch_file", {"path": "fix.py"})
        self.assertEqual(key, "write_file:fix.py")

    def test_create_file_normalized(self):
        key = _normalize_tool_key("create_file", {"file_path": "new.py"})
        self.assertEqual(key, "write_file:new.py")

    def test_search_normalized_truncated(self):
        long_query = "a" * 200
        key = _normalize_tool_key("grep_search", {"query": long_query})
        self.assertTrue(key.startswith("search:"))
        # Query should be truncated to 80 chars
        self.assertEqual(len(key), len("search:") + 80)

    def test_run_terminal_normalized_truncated(self):
        long_cmd = "echo " + "x" * 200
        key = _normalize_tool_key("run_terminal", {"command": long_cmd})
        self.assertTrue(key.startswith("run_terminal:"))
        self.assertEqual(len(key), len("run_terminal:") + 80)

    def test_memory_tools_normalized(self):
        key_r = _normalize_tool_key("remember", {"key": "user_pref"})
        key_c = _normalize_tool_key("recall", {"key": "user_pref"})
        key_f = _normalize_tool_key("forget", {"key": "user_pref"})
        self.assertEqual(key_r, "memory:user_pref")
        self.assertEqual(key_c, "memory:user_pref")
        self.assertEqual(key_f, "memory:user_pref")

    def test_unknown_tool_fallback(self):
        key = _normalize_tool_key("custom_tool", {"arg1": "value1"})
        self.assertEqual(key, "custom_tool:value1")

    def test_empty_params(self):
        key = _normalize_tool_key("read_file", {})
        self.assertEqual(key, "read_file:")

    def test_none_params(self):
        key = _normalize_tool_key("read_file", None)
        self.assertEqual(key, "read_file:")

    def test_empty_tool_name(self):
        key = _normalize_tool_key("", {"path": "x"})
        self.assertEqual(key, ":x")

    def test_case_insensitive(self):
        key = _normalize_tool_key("Read_File", {"path": "x.py"})
        self.assertEqual(key, "read_file:x.py")


# ════════════════════════════════════════════════════════════════════════════
# Test: TurnMetricsCollector
# ════════════════════════════════════════════════════════════════════════════


class TestTurnMetricsCollector(unittest.TestCase):
    """Test the per-request metrics collector."""

    def test_record_tool_call(self):
        c = TurnMetricsCollector()
        c.record_tool_call("read_file", {"path": "a.py"})
        self.assertEqual(len(c._tool_calls), 1)
        self.assertEqual(c._tool_calls[0]["tool"], "read_file")
        self.assertEqual(c._tool_calls[0]["normalized_key"], "read_file:a.py")

    def test_record_multiple_tool_calls(self):
        c = TurnMetricsCollector()
        c.record_tool_call("read_file", {"path": "a.py"})
        c.record_tool_call("write_file", {"path": "b.py"})
        c.record_tool_call("grep_search", {"query": "TODO"})
        self.assertEqual(len(c._tool_calls), 3)

    def test_repetition_detection_threshold(self):
        c = TurnMetricsCollector()
        # Same tool+path 3 times (>= REPETITION_THRESHOLD)
        for _ in range(REPETITION_THRESHOLD):
            c.record_tool_call("read_file", {"path": "same.py"})
        # Different tool
        c.record_tool_call("write_file", {"path": "other.py"})

        metrics = c.build_turn_metrics(
            session_id="s1", turn_id="t1", agent_id="a1", agent_name="Test",
            provider="test", model="test", prompt_version="v2",
            request_start_ts=100.0, request_end_ts=101.0,
        )
        self.assertEqual(metrics["tool_calls"], REPETITION_THRESHOLD + 1)
        self.assertEqual(metrics["repeated_tool_calls"], REPETITION_THRESHOLD)
        self.assertIn("read_file:same.py", metrics["repeated_tool_examples"])

    def test_repetition_below_threshold_not_flagged(self):
        c = TurnMetricsCollector()
        for _ in range(REPETITION_THRESHOLD - 1):
            c.record_tool_call("read_file", {"path": "same.py"})

        metrics = c.build_turn_metrics(
            session_id="s1", turn_id="t1", agent_id="a1", agent_name="Test",
            provider="test", model="test", prompt_version="v2",
            request_start_ts=100.0, request_end_ts=101.0,
        )
        self.assertEqual(metrics["repeated_tool_calls"], 0)
        self.assertEqual(metrics["repeated_tool_examples"], [])

    def test_repetition_examples_capped(self):
        c = TurnMetricsCollector()
        # Create more unique repeated keys than MAX_REPEATED_EXAMPLES
        for i in range(MAX_REPEATED_EXAMPLES + 3):
            for _ in range(REPETITION_THRESHOLD):
                c.record_tool_call("read_file", {"path": f"file_{i:03d}.py"})

        metrics = c.build_turn_metrics(
            session_id="s1", turn_id="t1", agent_id="a1", agent_name="Test",
            provider="test", model="test", prompt_version="v2",
            request_start_ts=100.0, request_end_ts=101.0,
        )
        self.assertLessEqual(len(metrics["repeated_tool_examples"]), MAX_REPEATED_EXAMPLES)

    def test_ttft_captures_first_event_only(self):
        c = TurnMetricsCollector()
        c.record_first_stream_event(100.5)
        c.record_first_stream_event(101.0)  # Should be ignored
        c.record_first_stream_event(102.0)  # Should be ignored
        self.assertEqual(c._first_stream_ts, 100.5)

    def test_ttft_none_when_no_stream_events(self):
        c = TurnMetricsCollector()
        metrics = c.build_turn_metrics(
            session_id="s1", turn_id="t1", agent_id="a1", agent_name="Test",
            provider="test", model="test", prompt_version="v2",
            request_start_ts=100.0, request_end_ts=101.0,
        )
        self.assertIsNone(metrics["time_to_first_token_ms"])

    def test_ttft_computed_correctly(self):
        c = TurnMetricsCollector()
        c.record_first_stream_event(100.250)  # 250ms after start

        metrics = c.build_turn_metrics(
            session_id="s1", turn_id="t1", agent_id="a1", agent_name="Test",
            provider="test", model="test", prompt_version="v2",
            request_start_ts=100.0, request_end_ts=101.0,
        )
        self.assertEqual(metrics["time_to_first_token_ms"], 250)

    def test_build_turn_metrics_returns_complete_dict(self):
        c = TurnMetricsCollector()
        metrics = c.build_turn_metrics(
            session_id="sess_abc", turn_id="20260206_190000_000000",
            agent_id="agent-1", agent_name="Gemini Flash",
            provider="google", model="gemini-2.0-flash",
            prompt_version="v2",
            request_start_ts=100.0, request_end_ts=102.5,
        )
        # Verify all required keys exist
        required_keys = [
            "timestamp", "session_id", "turn_id", "agent_id", "agent_name",
            "provider", "model", "prompt_version", "result_type",
            "total_input_tokens", "system_prompt_tokens", "messages_tokens",
            "tools_tokens", "base_prompt_tokens", "model_context_limit",
            "usage_percent", "tool_calls", "unique_tool_calls",
            "repeated_tool_calls", "repeated_tool_examples",
            "time_to_first_token_ms", "total_duration_ms",
            "warning", "danger",
        ]
        for key in required_keys:
            self.assertIn(key, metrics, f"Missing required key: {key}")

        # Verify values
        self.assertEqual(metrics["session_id"], "sess_abc")
        self.assertEqual(metrics["provider"], "google")
        self.assertEqual(metrics["total_duration_ms"], 2500)
        self.assertEqual(metrics["result_type"], "complete")

    def test_build_turn_metrics_with_token_stats(self):
        c = TurnMetricsCollector()
        c.set_token_stats({
            "total_input_tokens": 5000,
            "system_prompt_tokens": 3000,
            "messages_tokens": 1500,
            "tools_tokens": 500,
            "base_prompt_tokens": 2800,
            "model_context_limit": 128000,
            "usage_percent": 3.9,
            "warning": False,
            "danger": False,
        })

        metrics = c.build_turn_metrics(
            session_id="s1", turn_id="t1", agent_id="a1", agent_name="Test",
            provider="test", model="test", prompt_version="v2",
            request_start_ts=0, request_end_ts=1,
        )
        self.assertEqual(metrics["total_input_tokens"], 5000)
        self.assertEqual(metrics["system_prompt_tokens"], 3000)
        self.assertEqual(metrics["base_prompt_tokens"], 2800)
        self.assertEqual(metrics["model_context_limit"], 128000)

    def test_build_turn_metrics_without_token_stats(self):
        c = TurnMetricsCollector()
        # No set_token_stats called — should default to zeros
        metrics = c.build_turn_metrics(
            session_id="s1", turn_id="t1", agent_id="a1", agent_name="Test",
            provider="test", model="test", prompt_version="v2",
            request_start_ts=0, request_end_ts=1,
        )
        self.assertEqual(metrics["total_input_tokens"], 0)
        self.assertEqual(metrics["system_prompt_tokens"], 0)
        self.assertFalse(metrics["warning"])

    def test_unique_tool_calls_counted(self):
        c = TurnMetricsCollector()
        c.record_tool_call("read_file", {"path": "a.py"})
        c.record_tool_call("read_file", {"path": "a.py"})  # Duplicate
        c.record_tool_call("read_file", {"path": "b.py"})  # Different path
        c.record_tool_call("write_file", {"path": "c.py"})

        metrics = c.build_turn_metrics(
            session_id="s1", turn_id="t1", agent_id="a1", agent_name="Test",
            provider="test", model="test", prompt_version="v2",
            request_start_ts=0, request_end_ts=1,
        )
        self.assertEqual(metrics["tool_calls"], 4)
        self.assertEqual(metrics["unique_tool_calls"], 3)

    def test_result_type_propagated(self):
        c = TurnMetricsCollector()
        metrics = c.build_turn_metrics(
            session_id="s1", turn_id="t1", agent_id="a1", agent_name="Test",
            provider="test", model="test", prompt_version="v2",
            request_start_ts=0, request_end_ts=1,
            result_type="error",
        )
        self.assertEqual(metrics["result_type"], "error")


# ════════════════════════════════════════════════════════════════════════════
# Test: JSONL Metrics Sink
# ════════════════════════════════════════════════════════════════════════════


class TestMetricsLogger(unittest.TestCase):
    """Test the JSONL metrics sink (append, rotation, pruning)."""

    def setUp(self):
        self.tmp_dir = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def test_append_creates_directory_and_file(self):
        result = append_turn_metrics(self.tmp_dir, "test_session", {"key": "value"})
        self.assertIsNotNone(result)
        self.assertTrue(os.path.exists(result))
        metrics_dir = Path(self.tmp_dir) / "metrics"
        self.assertTrue(metrics_dir.exists())

    def test_append_writes_valid_jsonl(self):
        append_turn_metrics(self.tmp_dir, "sess1", {"turn": 1, "tokens": 100})
        append_turn_metrics(self.tmp_dir, "sess1", {"turn": 2, "tokens": 200})

        filepath = Path(self.tmp_dir) / "metrics" / "session_sess1.jsonl"
        lines = filepath.read_text(encoding="utf-8").strip().split("\n")
        self.assertEqual(len(lines), 2)

        # Both lines should be valid JSON
        obj1 = json.loads(lines[0])
        obj2 = json.loads(lines[1])
        self.assertEqual(obj1["turn"], 1)
        self.assertEqual(obj2["turn"], 2)

    def test_append_multiple_sessions(self):
        append_turn_metrics(self.tmp_dir, "sess_a", {"session": "a"})
        append_turn_metrics(self.tmp_dir, "sess_b", {"session": "b"})

        metrics_dir = Path(self.tmp_dir) / "metrics"
        files = list(metrics_dir.glob("*.jsonl"))
        self.assertEqual(len(files), 2)

    def test_append_never_raises(self):
        # Invalid relay_dir should not raise
        result = append_turn_metrics("/nonexistent/path/that/should/fail", "s1", {"x": 1})
        # Should return None (failure) but not raise
        # (On some OS this might actually create the dir, so just verify no exception)

    def test_append_with_non_serializable_data(self):
        # datetime default=str should handle this
        from datetime import datetime
        result = append_turn_metrics(self.tmp_dir, "s1", {
            "timestamp": datetime.now(),
            "data": {"nested": True},
        })
        self.assertIsNotNone(result)


class TestRotation(unittest.TestCase):
    """Test file rotation at MAX_LINES_PER_FILE."""

    def setUp(self):
        self.tmp_dir = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def test_no_rotation_below_limit(self):
        filepath = Path(self.tmp_dir) / "test.jsonl"
        with open(filepath, "w") as f:
            for i in range(100):
                f.write(json.dumps({"i": i}) + "\n")

        _rotate_if_needed(filepath, max_lines=MAX_LINES_PER_FILE)
        self.assertTrue(filepath.exists())
        # No rotation file should exist
        rotated = list(Path(self.tmp_dir).glob("test_*.jsonl"))
        self.assertEqual(len(rotated), 0)

    def test_rotation_at_limit(self):
        filepath = Path(self.tmp_dir) / "session_abc.jsonl"
        # Write exactly MAX_LINES_PER_FILE lines
        with open(filepath, "w") as f:
            for i in range(MAX_LINES_PER_FILE):
                f.write(json.dumps({"i": i}) + "\n")

        _rotate_if_needed(filepath, max_lines=MAX_LINES_PER_FILE)
        # Original should be gone (renamed)
        self.assertFalse(filepath.exists())
        # Rotated file should exist
        rotated = Path(self.tmp_dir) / "session_abc_001.jsonl"
        self.assertTrue(rotated.exists())

    def test_rotation_increments(self):
        filepath = Path(self.tmp_dir) / "session_abc.jsonl"

        # Create first rotation manually
        (Path(self.tmp_dir) / "session_abc_001.jsonl").write_text("old\n")

        # Write enough lines for rotation
        with open(filepath, "w") as f:
            for i in range(MAX_LINES_PER_FILE):
                f.write(json.dumps({"i": i}) + "\n")

        _rotate_if_needed(filepath, max_lines=MAX_LINES_PER_FILE)
        # Should be _002 since _001 already exists
        rotated_002 = Path(self.tmp_dir) / "session_abc_002.jsonl"
        self.assertTrue(rotated_002.exists())

    def test_count_lines_nonexistent(self):
        self.assertEqual(_count_lines(Path("/nonexistent/file.jsonl")), 0)

    def test_count_lines_empty(self):
        filepath = Path(self.tmp_dir) / "empty.jsonl"
        filepath.write_text("")
        self.assertEqual(_count_lines(filepath), 0)


class TestPruning(unittest.TestCase):
    """Test old rotated file pruning."""

    def setUp(self):
        self.tmp_dir = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def test_prune_old_rotated_files(self):
        metrics_dir = Path(self.tmp_dir)

        # Create a rotated file with old mtime
        old_file = metrics_dir / "session_abc_001.jsonl"
        old_file.write_text("old data\n")
        # Set mtime to 10 days ago
        old_mtime = time.time() - (10 * 86400)
        os.utime(old_file, (old_mtime, old_mtime))

        # Create a recent rotated file
        new_file = metrics_dir / "session_abc_002.jsonl"
        new_file.write_text("new data\n")

        _prune_old_metrics(metrics_dir, max_age_days=7)

        self.assertFalse(old_file.exists(), "Old rotated file should be pruned")
        self.assertTrue(new_file.exists(), "Recent rotated file should be kept")

    def test_prune_never_deletes_active_file(self):
        metrics_dir = Path(self.tmp_dir)

        # Create an active (non-rotated) file with old mtime
        active_file = metrics_dir / "session_abc.jsonl"
        active_file.write_text("active data\n")
        old_mtime = time.time() - (10 * 86400)
        os.utime(active_file, (old_mtime, old_mtime))

        _prune_old_metrics(metrics_dir, max_age_days=7)

        self.assertTrue(active_file.exists(), "Active file must never be pruned")

    def test_prune_handles_nonexistent_dir(self):
        # Should not raise
        _prune_old_metrics(Path("/nonexistent/dir"), max_age_days=7)


# ════════════════════════════════════════════════════════════════════════════
# Test: Integration (full pipeline)
# ════════════════════════════════════════════════════════════════════════════


class TestMetricsPipeline(unittest.TestCase):
    """Integration test: collector → build → append → read."""

    def setUp(self):
        self.tmp_dir = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def test_full_pipeline(self):
        collector = TurnMetricsCollector()

        # Simulate tool calls
        collector.record_tool_call("read_file", {"path": "main.py"})
        collector.record_tool_call("write_file", {"path": "out.py"})
        collector.record_tool_call("read_file", {"path": "main.py"})
        collector.record_tool_call("read_file", {"path": "main.py"})

        # Simulate TTFT
        start = time.time()
        collector.record_first_stream_event(start + 0.3)

        # Simulate token stats
        collector.set_token_stats({
            "total_input_tokens": 4500,
            "system_prompt_tokens": 3000,
            "messages_tokens": 1200,
            "tools_tokens": 300,
            "base_prompt_tokens": 2500,
            "model_context_limit": 128000,
            "usage_percent": 3.5,
            "warning": False,
            "danger": False,
        })

        # Build metrics
        metrics = collector.build_turn_metrics(
            session_id="integration_test",
            turn_id="20260206_190000_000000",
            agent_id="agent-1",
            agent_name="Gemini Flash",
            provider="google",
            model="gemini-2.0-flash",
            prompt_version="v2",
            request_start_ts=start,
            request_end_ts=start + 2.0,
        )

        # Append to JSONL
        result = append_turn_metrics(self.tmp_dir, "integration_test", metrics)
        self.assertIsNotNone(result)

        # Read and verify
        filepath = Path(self.tmp_dir) / "metrics" / "session_integration_test.jsonl"
        self.assertTrue(filepath.exists())

        line = filepath.read_text(encoding="utf-8").strip()
        obj = json.loads(line)

        # Verify identity fields
        self.assertEqual(obj["session_id"], "integration_test")
        self.assertEqual(obj["provider"], "google")
        self.assertEqual(obj["model"], "gemini-2.0-flash")
        self.assertEqual(obj["prompt_version"], "v2")

        # Verify token fields
        self.assertEqual(obj["total_input_tokens"], 4500)
        self.assertEqual(obj["system_prompt_tokens"], 3000)
        self.assertEqual(obj["base_prompt_tokens"], 2500)

        # Verify tool fields
        self.assertEqual(obj["tool_calls"], 4)
        self.assertEqual(obj["unique_tool_calls"], 2)
        self.assertEqual(obj["repeated_tool_calls"], 3)  # read_file:main.py 3x
        self.assertIn("read_file:main.py", obj["repeated_tool_examples"])

        # Verify latency (use tolerance for floating-point timing)
        self.assertAlmostEqual(obj["total_duration_ms"], 2000, delta=50)
        self.assertAlmostEqual(obj["time_to_first_token_ms"], 300, delta=50)

    def test_metrics_json_serializable(self):
        """Ensure the metrics dict is fully JSON-serializable."""
        collector = TurnMetricsCollector()
        metrics = collector.build_turn_metrics(
            session_id="s1", turn_id="t1", agent_id="a1", agent_name="Test",
            provider="test", model="test", prompt_version="v2",
            request_start_ts=0, request_end_ts=1,
        )
        # Should not raise
        serialized = json.dumps(metrics, ensure_ascii=False, default=str)
        # Should round-trip
        deserialized = json.loads(serialized)
        self.assertEqual(deserialized["session_id"], "s1")


# ════════════════════════════════════════════════════════════════════════════
# Test: Constants & Config Validation
# ════════════════════════════════════════════════════════════════════════════


class TestMetricsConstants(unittest.TestCase):
    """Validate Phase 9 constants are sensible."""

    def test_max_lines_positive(self):
        self.assertGreater(MAX_LINES_PER_FILE, 0)
        self.assertEqual(MAX_LINES_PER_FILE, 10_000)

    def test_repetition_threshold(self):
        self.assertEqual(REPETITION_THRESHOLD, 3)

    def test_max_repeated_examples(self):
        self.assertEqual(MAX_REPEATED_EXAMPLES, 5)


if __name__ == "__main__":
    unittest.main()
