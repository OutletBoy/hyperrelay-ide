"""oneengine-a: the browser walk, desktop 1280 and phone 390, as a pytest test.

Runs tests/oneengine_browser_walk.py (the real server in a throwaway data
folder, no keys, the stand-in provider, headless Chromium): the engine badge is
absent, a typed send reaches /api/engine-rebuild/chat and the reply shows -- on
desktop, on the phone shell, and with a stored 'stable' setting -- and an old
route answers the plain refusal. Screenshots go to pytest's temp folder.

Plan: docs/PLANS/rebuild-engine/2026-10-29-oneengine-the-new-engine-is-the-only-engine.md
Run:  py -m pytest tests/test_oneengine_browser.py -q
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent

pytest.importorskip("playwright.sync_api", reason="playwright is not installed")


def _walk():
    spec = importlib.util.spec_from_file_location("oneengine_browser_walk", HERE / "oneengine_browser_walk.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


def test_one_engine_walk_desktop_phone_and_stored_stable(tmp_path):
    walk = _walk()
    walk.results.clear()
    assert walk.main(str(tmp_path)) == 0, "a walk check failed (see the PASS/FAIL lines above)"
    assert len(walk.results) >= 19 and all(walk.results)
