"""masterred4 part c -- wheel_tokens reads the resolved capability profile (C1-C3).

Plan: docs/PLANS/loop-cost-and-ops/2026-11-24-masterred4-the-nightly-is-green-again.md
(Part c: C1-C3 and the Inputs table).

Each test exercises the real get_token_limit / get_token_stats / encoding lookup
in server/engine_rebuild/wheel_tokens.py.
"""
from __future__ import annotations

import inspect
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from server.engine_rebuild import context_wheel_stats  # noqa: E402
from server.engine_rebuild import wheel_tokens  # noqa: E402
from server.engine_rebuild.capabilities import profile as profilelib  # noqa: E402
from server.engine_rebuild.capabilities import resolver as resolverlib  # noqa: E402

SAFE_FLOOR = profilelib.CapabilityProfile.__dataclass_fields__["context_window"].default  # 128_000


def test_mr4c_empty_model_floor():
    """Empty model name returns the safe floor and default cl100k_base encoding;
    no hardcoded model default or lookup tables remain (C1-C3)."""
    assert not hasattr(wheel_tokens, "TOKEN_LIMITS")
    assert not hasattr(wheel_tokens, "_MODEL_ENCODING_MAP")
    assert inspect.signature(wheel_tokens.get_token_stats).parameters["model"].default == ""
    assert inspect.signature(context_wheel_stats.get_comprehensive_context_stats).parameters["model"].default == ""

    assert wheel_tokens.get_token_limit("") == SAFE_FLOOR
    stats = wheel_tokens.get_token_stats(system_prompt="hello world")
    assert stats["model_context_limit"] == SAFE_FLOOR
    assert wheel_tokens._DEFAULT_ENCODING == "cl100k_base"
    enc = wheel_tokens._get_tiktoken_encoding("")
    if enc is not None:
        assert getattr(enc, "name", "") == "cl100k_base"


def test_mr4c_unknown_model_floor(monkeypatch):
    """A 500-char unknown model returns the safe floor without crashing, and
    get_token_limit reads the resolved capability profile rather than a table (C1)."""
    huge_unknown = "unknown-" + ("x" * 492)
    assert len(huge_unknown) == 500
    assert wheel_tokens.get_token_limit(huge_unknown) == SAFE_FLOOR
    stats = wheel_tokens.get_token_stats(system_prompt="hello", model=huge_unknown)
    assert stats["model_context_limit"] == SAFE_FLOOR

    # Prove get_token_limit consults capabilities.resolver.resolve() directly.
    seen = []

    def fake_resolve(model_id, record, **kwargs):
        seen.append(model_id)
        return SimpleNamespace(context_window=420_000)

    monkeypatch.setattr(resolverlib, "resolve", fake_resolve)
    assert wheel_tokens.get_token_limit("custom-profile-model") == 420_000
    assert seen == ["custom-profile-model"]


def test_mr4c_profile_unreadable_floor(monkeypatch):
    """When the capability profile cannot be read, get_token_limit, get_token_stats,
    and encoding lookup fall back to the safe floor and default encoding with no crash (C1-C2)."""
    def boom(*args, **kwargs):
        raise OSError("capability profile unreadable")

    monkeypatch.setattr(resolverlib, "resolve", boom)
    assert wheel_tokens.get_token_limit("any-model-id") == SAFE_FLOOR
    stats = wheel_tokens.get_token_stats(system_prompt="hello", model="any-model-id")
    assert stats["model_context_limit"] == SAFE_FLOOR
    enc = wheel_tokens._get_tiktoken_encoding("any-model-id")
    if enc is not None:
        assert getattr(enc, "name", "") == "cl100k_base"
