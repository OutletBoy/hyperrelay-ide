"""HERMETIC RELAY DIR for the sprint_epic_b suite (2026-07-11).

The frozen-oracle replay (test_b3a_view_parity / test_b3_5_repoints /
test_b3_5_metadata) and several tripwires froze L3-manifest-resolution
expectations -- but resolve()/the catalog views read the L2 live cache from the
DEFAULT relay dir (HYPERRELAY_RELAY_DIR or ./relay). The moment the add flow is
used on a dev machine, relay/capability_cache.json EXISTS (live discovery
data), and L2 evidence legitimately overrides L3 values INSIDE the tests --
observed 2026-07-11: 8 false-red failures (claude-* parity + the R6 echo
tripwire) the first time the machine carried a real cache. The inverse is
worse: a live cache could mask a REAL manifest regression (false-green) on the
abort gate.

Fix: pin the suite to a fresh, EMPTY relay dir for this package's tests -- the gate
tests the LAYER (manifest/floor/merge), never this machine's cache. Tests that
exercise L2 behavior on purpose already pass an explicit relay_dir/tmp_path and
are unaffected. Do NOT remove this pin; do NOT point the replay at a machine
cache (the maintenance protocol in
docs/Master-Project-Guide/rebuild/backend/capabilities.md cites this file).
"""
from __future__ import annotations

import tempfile

import pytest


# Package scope, not a bare os.environ write at import: the import-time pin
# outlived this package and pointed every later test in the same session at the
# empty dir (2026-10-27: tests/settings_redesign/test_api_keys.py lost its saved
# model list whenever this package ran first). The readers take the variable at
# call time (live_cache.py, model_list_store.py), so the fixture covers them.
# TemporaryDirectory removes the dir, read-only files included; a bare mkdtemp
# here was never removed: 32 `hr-hermetic-relay-*` folders on 2026-09-23
# (diskkeeper D2, ADR-138).
@pytest.fixture(scope="package", autouse=True)
def _hermetic_relay_dir():
    with tempfile.TemporaryDirectory(prefix="hr-hermetic-relay-") as path:
        with pytest.MonkeyPatch.context() as mp:
            mp.setenv("HYPERRELAY_RELAY_DIR", path)
            yield path
