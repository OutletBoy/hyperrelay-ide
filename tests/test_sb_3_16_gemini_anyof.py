"""SB-3.16 lockdown tests -- anyOf must pass through the Gemini schema sanitizer.

Defect context: ``_GEMINI_UNSUPPORTED_KEYS`` historically included ``"anyOf"``,
causing the sanitizer to strip discriminated-union schemas before they reached
Gemini's function_declarations.  The current Gemini Schema spec supports anyOf
(https://ai.google.dev/api/caching#schema, accessed 2026-04-26), so the key was
removed from the greylist.

These tests lock in the corrected contract at the unit level (audit seal 27bab83,
Phase 3 Tranche 3 Group G5 Task 9).
"""
from __future__ import annotations

import pytest

from server.engine_rebuild.google_stream import (
    _GEMINI_UNSUPPORTED_KEYS,
    _gemini_safe_schema,
)


# ---------------------------------------------------------------------------
# Constant-level lockdown
# ---------------------------------------------------------------------------


def test_anyof_not_in_unsupported_keys_constant():
    """anyOf must not appear in the greylist constant (SB-3.16 regression lock)."""
    assert "anyOf" not in _GEMINI_UNSUPPORTED_KEYS, (
        "anyOf was re-added to _GEMINI_UNSUPPORTED_KEYS -- this regresses SB-3.16. "
        "Gemini's Schema spec supports anyOf; it must not be stripped."
    )


# ---------------------------------------------------------------------------
# Pass-through tests
# ---------------------------------------------------------------------------


def test_anyof_passes_through_sanitizer_unchanged():
    """A top-level anyOf schema survives the sanitizer with its value intact."""
    schema = {
        "type": "object",
        "description": "A polymorphic payload",
        "anyOf": [
            {"type": "string"},
            {"type": "integer"},
            {"type": "object", "properties": {"id": {"type": "string"}}},
        ],
    }
    result = _gemini_safe_schema(schema)
    assert "anyOf" in result, "anyOf must not be stripped (SB-3.16)"
    assert result["anyOf"] == schema["anyOf"], "anyOf value must be unchanged"
    assert result["description"] == schema["description"]


def test_anyof_inside_properties_preserved():
    """anyOf nested inside a properties sub-schema survives the recursive walk."""
    schema = {
        "type": "object",
        "properties": {
            "value": {
                "anyOf": [
                    {"type": "string"},
                    {"type": "null"},
                ],
                "description": "String or null",
            },
            "count": {"type": "integer"},
        },
        "additionalProperties": False,
    }
    result = _gemini_safe_schema(schema)
    value_sub = result["properties"]["value"]
    assert "anyOf" in value_sub, "anyOf inside properties.value must survive"
    assert value_sub["anyOf"] == [{"type": "string"}, {"type": "null"}]
    # additionalProperties at the top level must still be stripped
    assert "additionalProperties" not in result


def test_anyof_inside_items_preserved():
    """anyOf inside an array items sub-schema survives the recursive walk."""
    schema = {
        "type": "object",
        "properties": {
            "tags": {
                "type": "array",
                "items": {
                    "anyOf": [
                        {"type": "string"},
                        {"type": "integer"},
                    ],
                },
            },
        },
    }
    result = _gemini_safe_schema(schema)
    items = result["properties"]["tags"]["items"]
    assert "anyOf" in items, "anyOf inside items must survive the recursive walk"
    assert items["anyOf"] == [{"type": "string"}, {"type": "integer"}]


# ---------------------------------------------------------------------------
# Regression guard -- other unsupported keys still pruned
# ---------------------------------------------------------------------------


def test_other_unsupported_keys_still_pruned():
    """Confirming that removing anyOf from the greylist did not widen the hole:
    allOf, oneOf, not, $schema, etc. must still be stripped."""
    schema = {
        "type": "object",
        "$schema": "http://json-schema.org/draft-07/schema#",
        "allOf": [{"type": "object"}],
        "oneOf": [{"type": "string"}, {"type": "integer"}],
        "not": {"type": "null"},
        "anyOf": [{"type": "string"}],  # must SURVIVE
        "if": {"type": "object"},
        "then": {"type": "object"},
        "else": {"type": "object"},
        "additionalProperties": False,
        "patternProperties": {"^x_": {"type": "string"}},
        "propertyNames": {"pattern": "^[a-z]+$"},
        "properties": {
            "score": {"type": "number", "exclusiveMinimum": 0, "exclusiveMaximum": 100},
        },
    }
    result = _gemini_safe_schema(schema)

    # Keys that must still be stripped:
    for still_banned in (
        "$schema", "allOf", "oneOf", "not",
        "if", "then", "else",
        "additionalProperties", "patternProperties", "propertyNames",
    ):
        assert still_banned not in result, (
            f"{still_banned!r} survived sanitization -- greylist regression"
        )
    assert "exclusiveMinimum" not in result["properties"]["score"]
    assert "exclusiveMaximum" not in result["properties"]["score"]

    # anyOf must still be present:
    assert "anyOf" in result, "anyOf must pass through (SB-3.16)"
    assert result["anyOf"] == [{"type": "string"}]
