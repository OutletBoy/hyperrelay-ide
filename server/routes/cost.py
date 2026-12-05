"""
T7.2 Route Handlers — Cost Telemetry Dashboard
================================================
Handles: /api/cost/summary (GET)

Returns aggregated cache telemetry data for the frontend cost dashboard.

Query parameters:
    - since: ISO timestamp to filter records (optional)
    - provider: Filter to a single provider (optional)
    - period: "session" | "day" | "week" | "all" (default: "all")

Created: T0 Phase B — 2026-03-22
"""

from datetime import datetime, timedelta, timezone

from server.routes.handler_utils import send_json_response, send_json_error
from server.routes.shared_state import state
from server.services.cost_summary import (
    read_telemetry_records,
    aggregate_summary,
    get_jsonl_path,
)
from server.services.cache_telemetry_summary import summarize_cache_records


# ═══════════════════════════════════════════════════════════════════
# GET handlers
# ═══════════════════════════════════════════════════════════════════

def handle_get(handler, path, query):
    """Handle GET requests for cost endpoints.
    Returns True if handled, False to fall through."""
    if path == "/api/cost/summary":
        return _get_cost_summary(handler, query)
    if path == "/api/cost/cache-telemetry":
        return _get_cache_telemetry(handler)
    return False


# ═══════════════════════════════════════════════════════════════════
# POST handlers (none currently)
# ═══════════════════════════════════════════════════════════════════

def handle_post(handler, path):
    """Handle POST requests for cost endpoints.
    Returns True if handled, False to fall through."""
    return False


# ═══════════════════════════════════════════════════════════════════
# Implementation
# ═══════════════════════════════════════════════════════════════════

def _get_cost_summary(handler, query):
    """GET /api/cost/summary — Return aggregated cache telemetry."""
    relay_dir = state.relay_dir
    if not relay_dir:
        send_json_error(handler, "Relay directory not configured", status=500)
        return True

    # Parse query params
    provider = query.get("provider", [None])[0]
    period = query.get("period", ["all"])[0]

    # Compute 'since' from period
    since = query.get("since", [None])[0]
    if not since and period != "all":
        now = datetime.now(timezone.utc)
        if period == "session":
            # Since server started
            if state.server_started_at:
                since = datetime.fromtimestamp(
                    state.server_started_at, tz=timezone.utc
                ).strftime("%Y-%m-%dT%H:%M:%SZ")
        elif period == "day":
            since = (now - timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
        elif period == "week":
            since = (now - timedelta(weeks=1)).strftime("%Y-%m-%dT%H:%M:%SZ")

    records = read_telemetry_records(relay_dir, since=since, provider=provider)
    summary = aggregate_summary(records)

    # Add metadata
    jsonl_path = get_jsonl_path(relay_dir)
    summary["jsonl_exists"] = jsonl_path.exists()
    summary["period"] = period
    if provider:
        summary["provider_filter"] = provider

    send_json_response(handler, {"ok": True, **summary})
    return True


def _get_cache_telemetry(handler):
    """GET /api/cost/cache-telemetry - the Rebuild prompt-cache read side (C3).

    Separate from ``/api/cost/summary`` on purpose. That endpoint reads the
    historical ``cost_telemetry.jsonl``; this one reads the Rebuild engine's
    LIVE retained record buffer, which is what C2 actually populates. Folding
    them would silently mix two sources with different lifetimes and different
    schemas, and a dashboard cannot report honestly on a number whose origin it
    cannot name.

    Needs no relay_dir: the records are in memory, so this endpoint answers
    even on a relay that has never written a telemetry file.
    """
    send_json_response(handler, {"ok": True, **summarize_cache_records()})
    return True
