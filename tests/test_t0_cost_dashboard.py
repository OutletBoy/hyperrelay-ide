"""
T0 Cost Optimization — Phase B Tests
=====================================
Verifies:
1. cost_summary.read_telemetry_records reads/filters JSONL correctly
2. cost_summary.aggregate_summary produces correct totals/breakdowns
3. Edge cases: empty file, malformed lines, missing fields
4. Route handler GET /api/cost/summary returns correct JSON

Run:  py -m pytest tests/test_t0_cost_dashboard.py -v
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

# Ensure project root is on sys.path
_ROOT = str(Path(__file__).resolve().parent.parent)
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from server.services.cost_summary import (
    read_telemetry_records,
    aggregate_summary,
    get_cost_data_dir,
    get_jsonl_path,
)


# ════════════════════════════════════════════════════════════════════════════
# Fixtures
# ════════════════════════════════════════════════════════════════════════════

SAMPLE_RECORDS = [
    {
        "provider": "anthropic",
        "model": "claude-sonnet-4-20250514",
        "total_input_tokens": 5000,
        "cached_tokens": 3000,
        "cache_write_tokens": 500,
        "uncached_tokens": 1500,
        "output_tokens": 800,
        "estimated_savings_usd": 0.0081,
        "timestamp": "2026-03-21T10:00:00Z",
        "cache_hit_rate": 0.6,
    },
    {
        "provider": "openai",
        "model": "gpt-4o",
        "total_input_tokens": 3000,
        "cached_tokens": 2000,
        "cache_write_tokens": 0,
        "uncached_tokens": 1000,
        "output_tokens": 500,
        "estimated_savings_usd": 0.0025,
        "timestamp": "2026-03-21T11:00:00Z",
        "cache_hit_rate": 0.6667,
    },
    {
        "provider": "anthropic",
        "model": "claude-sonnet-4-20250514",
        "total_input_tokens": 4000,
        "cached_tokens": 3500,
        "cache_write_tokens": 0,
        "uncached_tokens": 500,
        "output_tokens": 600,
        "estimated_savings_usd": 0.0095,
        "timestamp": "2026-03-20T15:00:00Z",
        "cache_hit_rate": 0.875,
    },
]


@pytest.fixture
def relay_dir_with_data(tmp_path):
    """Create a temporary relay dir with sample JSONL data."""
    cost_dir = tmp_path / "cost"
    cost_dir.mkdir()
    jsonl_path = cost_dir / "cost_telemetry.jsonl"
    with open(jsonl_path, "w", encoding="utf-8") as f:
        for record in SAMPLE_RECORDS:
            f.write(json.dumps(record) + "\n")
    return str(tmp_path)


@pytest.fixture
def empty_relay_dir(tmp_path):
    """Create a temporary relay dir with no cost data."""
    return str(tmp_path)


@pytest.fixture
def relay_dir_empty_jsonl(tmp_path):
    """Create a temporary relay dir with an empty JSONL file."""
    cost_dir = tmp_path / "cost"
    cost_dir.mkdir()
    (cost_dir / "cost_telemetry.jsonl").touch()
    return str(tmp_path)


# ════════════════════════════════════════════════════════════════════════════
# Path helpers
# ════════════════════════════════════════════════════════════════════════════

class TestPathHelpers:
    def test_get_cost_data_dir(self):
        result = get_cost_data_dir("/some/relay")
        assert result == os.path.join("/some/relay", "cost")

    def test_get_jsonl_path(self):
        result = get_jsonl_path("/some/relay")
        assert result == Path("/some/relay/cost/cost_telemetry.jsonl")


# ════════════════════════════════════════════════════════════════════════════
# read_telemetry_records
# ════════════════════════════════════════════════════════════════════════════

class TestReadTelemetryRecords:
    def test_reads_all_records(self, relay_dir_with_data):
        records = read_telemetry_records(relay_dir_with_data)
        assert len(records) == 3

    def test_returns_newest_first(self, relay_dir_with_data):
        records = read_telemetry_records(relay_dir_with_data)
        assert records[0]["timestamp"] > records[-1]["timestamp"]

    def test_filter_by_provider(self, relay_dir_with_data):
        records = read_telemetry_records(relay_dir_with_data, provider="anthropic")
        assert len(records) == 2
        assert all(r["provider"] == "anthropic" for r in records)

    def test_filter_by_since(self, relay_dir_with_data):
        records = read_telemetry_records(
            relay_dir_with_data, since="2026-03-21T00:00:00Z"
        )
        assert len(records) == 2
        assert all(r["timestamp"] >= "2026-03-21T00:00:00Z" for r in records)

    def test_combined_filters(self, relay_dir_with_data):
        records = read_telemetry_records(
            relay_dir_with_data,
            since="2026-03-21T00:00:00Z",
            provider="anthropic",
        )
        assert len(records) == 1
        assert records[0]["provider"] == "anthropic"
        assert records[0]["timestamp"] == "2026-03-21T10:00:00Z"

    def test_no_jsonl_file(self, empty_relay_dir):
        records = read_telemetry_records(empty_relay_dir)
        assert records == []

    def test_empty_jsonl_file(self, relay_dir_empty_jsonl):
        records = read_telemetry_records(relay_dir_empty_jsonl)
        assert records == []

    def test_malformed_lines_skipped(self, tmp_path):
        cost_dir = tmp_path / "cost"
        cost_dir.mkdir()
        jsonl_path = cost_dir / "cost_telemetry.jsonl"
        with open(jsonl_path, "w", encoding="utf-8") as f:
            f.write(json.dumps(SAMPLE_RECORDS[0]) + "\n")
            f.write("NOT VALID JSON\n")
            f.write("\n")
            f.write(json.dumps(SAMPLE_RECORDS[1]) + "\n")
        records = read_telemetry_records(str(tmp_path))
        assert len(records) == 2


# ════════════════════════════════════════════════════════════════════════════
# aggregate_summary
# ════════════════════════════════════════════════════════════════════════════

class TestAggregateSummary:
    def test_empty_records(self):
        result = aggregate_summary([])
        assert result["record_count"] == 0
        assert result["totals"]["total_input_tokens"] == 0
        assert result["by_provider"] == {}
        assert result["by_day"] == []

    def test_totals_computed(self):
        result = aggregate_summary(SAMPLE_RECORDS)
        t = result["totals"]
        assert t["total_input_tokens"] == 12000  # 5000+3000+4000
        assert t["cached_tokens"] == 8500  # 3000+2000+3500
        assert t["cache_write_tokens"] == 500
        assert t["output_tokens"] == 1900  # 800+500+600
        assert t["request_count"] == 3
        assert result["record_count"] == 3

    def test_cache_hit_rate(self):
        result = aggregate_summary(SAMPLE_RECORDS)
        t = result["totals"]
        expected_rate = 8500 / 12000
        assert abs(t["cache_hit_rate"] - round(expected_rate, 4)) < 0.001

    def test_by_provider_breakdown(self):
        result = aggregate_summary(SAMPLE_RECORDS)
        bp = result["by_provider"]
        assert "anthropic" in bp
        assert "openai" in bp
        assert bp["anthropic"]["request_count"] == 2
        assert bp["openai"]["request_count"] == 1
        assert bp["anthropic"]["total_input_tokens"] == 9000  # 5000+4000
        assert bp["openai"]["cached_tokens"] == 2000

    def test_by_day_breakdown(self):
        result = aggregate_summary(SAMPLE_RECORDS)
        days = result["by_day"]
        assert len(days) == 2
        # Newest first
        assert days[0]["date"] == "2026-03-21"
        assert days[1]["date"] == "2026-03-20"
        assert days[0]["request_count"] == 2
        assert days[1]["request_count"] == 1

    def test_savings_aggregated(self):
        result = aggregate_summary(SAMPLE_RECORDS)
        t = result["totals"]
        expected = 0.0081 + 0.0025 + 0.0095
        assert abs(t["estimated_savings_usd"] - round(expected, 6)) < 0.0001

    def test_single_record(self):
        result = aggregate_summary([SAMPLE_RECORDS[0]])
        assert result["record_count"] == 1
        assert result["totals"]["total_input_tokens"] == 5000
        assert len(result["by_provider"]) == 1
        assert len(result["by_day"]) == 1


# ════════════════════════════════════════════════════════════════════════════
# Route handler (GET /api/cost/summary)
# ════════════════════════════════════════════════════════════════════════════

class TestCostRoute:
    def _make_handler(self, query_string=""):
        """Create a mock HTTP handler."""
        handler = MagicMock()
        handler.path = f"/api/cost/summary{'?' + query_string if query_string else ''}"
        handler.wfile = MagicMock()
        handler.send_response = MagicMock()
        handler.send_header = MagicMock()
        handler.end_headers = MagicMock()
        return handler

    def test_handle_get_dispatches(self, relay_dir_with_data):
        from server.routes.cost import handle_get

        handler = self._make_handler()
        query = {"period": ["all"]}

        with patch("server.routes.cost.state") as mock_state:
            mock_state.relay_dir = relay_dir_with_data
            mock_state.server_started_at = 0
            result = handle_get(handler, "/api/cost/summary", query)

        assert result is True
        handler.send_response.assert_called_once_with(200)

    def test_handle_get_returns_json(self, relay_dir_with_data):
        from server.routes.cost import handle_get

        handler = self._make_handler()
        query = {"period": ["all"]}

        with patch("server.routes.cost.state") as mock_state:
            mock_state.relay_dir = relay_dir_with_data
            mock_state.server_started_at = 0
            handle_get(handler, "/api/cost/summary", query)

        # Extract the JSON payload written to wfile
        written = handler.wfile.write.call_args[0][0]
        data = json.loads(written.decode("utf-8"))
        assert data["ok"] is True
        assert data["record_count"] == 3
        assert "totals" in data
        assert "by_provider" in data

    def test_handle_get_with_provider_filter(self, relay_dir_with_data):
        from server.routes.cost import handle_get

        handler = self._make_handler()
        query = {"period": ["all"], "provider": ["anthropic"]}

        with patch("server.routes.cost.state") as mock_state:
            mock_state.relay_dir = relay_dir_with_data
            mock_state.server_started_at = 0
            handle_get(handler, "/api/cost/summary", query)

        written = handler.wfile.write.call_args[0][0]
        data = json.loads(written.decode("utf-8"))
        assert data["record_count"] == 2
        assert data["provider_filter"] == "anthropic"

    def test_handle_get_no_relay_dir(self):
        from server.routes.cost import handle_get

        handler = self._make_handler()
        query = {}

        with patch("server.routes.cost.state") as mock_state:
            mock_state.relay_dir = ""
            result = handle_get(handler, "/api/cost/summary", query)

        assert result is True
        handler.send_response.assert_called_once_with(500)

    def test_handle_get_unknown_path(self):
        from server.routes.cost import handle_get

        result = handle_get(MagicMock(), "/api/cost/unknown", {})
        assert result is False

    def test_handle_post_returns_false(self):
        from server.routes.cost import handle_post

        result = handle_post(MagicMock(), "/api/cost/summary")
        assert result is False

    def test_period_day_filter(self, relay_dir_with_data):
        from server.routes.cost import handle_get

        handler = self._make_handler()
        query = {"period": ["day"]}

        with patch("server.routes.cost.state") as mock_state:
            mock_state.relay_dir = relay_dir_with_data
            mock_state.server_started_at = 0
            handle_get(handler, "/api/cost/summary", query)

        written = handler.wfile.write.call_args[0][0]
        data = json.loads(written.decode("utf-8"))
        assert data["ok"] is True
        assert data["period"] == "day"


# ════════════════════════════════════════════════════════════════════════════
# Regression: _accumulate type safety (corrupted JSONL values)
# ════════════════════════════════════════════════════════════════════════════


class TestAccumulateTypeSafety:
    """_accumulate must handle corrupted JSONL values (strings, None, etc.)
    without crashing."""

    def test_string_token_values_coerced(self):
        """Token fields as strings should be coerced to int."""
        records = [
            {
                "provider": "anthropic",
                "model": "claude-sonnet-4",
                "total_input_tokens": "5000",
                "cached_tokens": "3000",
                "cache_write_tokens": "500",
                "uncached_tokens": "1500",
                "output_tokens": "800",
                "estimated_savings_usd": "0.012",
                "timestamp": "2026-03-21T16:00:00Z",
                "cache_hit_rate": 0.6,
            }
        ]
        result = aggregate_summary(records)
        assert result["totals"]["total_input_tokens"] == 5000
        assert result["totals"]["cached_tokens"] == 3000
        assert result["totals"]["estimated_savings_usd"] == 0.012

    def test_none_token_values_coerced(self):
        """None values should be treated as 0."""
        records = [
            {
                "provider": "openai",
                "model": "gpt-5",
                "total_input_tokens": None,
                "cached_tokens": None,
                "output_tokens": None,
                "estimated_savings_usd": None,
                "timestamp": "2026-03-21T16:00:00Z",
            }
        ]
        result = aggregate_summary(records)
        assert result["totals"]["total_input_tokens"] == 0
        assert result["totals"]["cached_tokens"] == 0
        assert result["totals"]["estimated_savings_usd"] == 0.0

    def test_missing_fields_default_to_zero(self):
        """Records with missing token fields should still aggregate."""
        records = [
            {
                "provider": "google",
                "model": "gemini-3",
                "timestamp": "2026-03-21T16:00:00Z",
            }
        ]
        result = aggregate_summary(records)
        assert result["totals"]["total_input_tokens"] == 0
        assert result["record_count"] == 1

    def test_mixed_valid_and_corrupted(self):
        """A mix of valid and corrupted records should still sum correctly."""
        records = [
            {
                "provider": "anthropic",
                "model": "claude-sonnet-4",
                "total_input_tokens": 5000,
                "cached_tokens": 3000,
                "uncached_tokens": 2000,
                "output_tokens": 800,
                "estimated_savings_usd": 0.01,
                "timestamp": "2026-03-21T16:00:00Z",
            },
            {
                "provider": "anthropic",
                "model": "claude-sonnet-4",
                "total_input_tokens": "invalid",
                "cached_tokens": None,
                "output_tokens": "abc",
                "estimated_savings_usd": "not_a_number",
                "timestamp": "2026-03-21T17:00:00Z",
            },
        ]
        result = aggregate_summary(records)
        assert result["totals"]["total_input_tokens"] == 5000
        assert result["totals"]["cached_tokens"] == 3000
        assert result["record_count"] == 2
