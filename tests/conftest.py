"""Pytest autouse git-config wall for root tests/ (gitwall G1).

Loads tools/cc-relay/tests/gitwall_lib.py by file path without adding
tools/cc-relay to sys.path (LESSONS 322: never shadow the root tests package).
"""

import importlib.util
import os
import tempfile
from pathlib import Path

import pytest

# persona b1 (2026-12-03): a server a test starts runs the persona move on start, and
# its default home is the person's real ~/HyperRelay. Every test process, and every
# server it starts (the env is inherited), gets a throwaway home instead.
if not os.environ.get("HYPERRELAY_PERSONA_HOME"):
    os.environ["HYPERRELAY_PERSONA_HOME"] = tempfile.mkdtemp(prefix="hr-persona-home-")
# persona-movefix (2026-12-04): and no server a test starts runs that move at all -- one
# started from the repo reads the repo's relay/ (in the main tree the person's own), and
# its record would name the throwaway home above. server/background_services.py reads it.
os.environ.setdefault("HYPERRELAY_PERSONA_MOVE", "off")

_HERE = Path(__file__).resolve().parent
_LIB_PATH = _HERE.parent / "tools" / "cc-relay" / "tests" / "gitwall_lib.py"


def _load_gitwall():
    spec = importlib.util.spec_from_file_location("_root_gitwall_lib", str(_LIB_PATH))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


_gitwall_lib = _load_gitwall()
_WALL = _gitwall_lib.Wall(start_dir=_HERE)


@pytest.fixture(autouse=True)
def _isolate_relay_state_home(monkeypatch, tmp_path):
    """prioritylane-b B4: keep product tests from reading the person's real
    loop settings file (settings.personal.json) via vertex_priority."""
    monkeypatch.setenv("CC_RELAY_STATE_HOME", str(tmp_path / "cc-relay-state"))


@pytest.fixture(autouse=True)
def _gitwall_guard():
    saved = _WALL.before()
    try:
        yield
    finally:
        problem = _WALL.after(saved)
        if problem:
            pytest.fail(problem, pytrace=False)
