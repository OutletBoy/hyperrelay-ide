"""tests/sprint_epic_b pins HYPERRELAY_RELAY_DIR to an empty dir for its own
tests. The pin must end with the package: on 2026-10-27 an import-time pin
outlived it and failed tests/settings_redesign/test_api_keys.py whenever
sprint_epic_b ran first in the same session."""
import os
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]


def test_a_later_test_does_not_inherit_the_packages_relay_dir():
    env = dict(os.environ)
    env.pop("HYPERRELAY_RELAY_DIR", None)
    run = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider",
         "tests/sprint_epic_b/test_b4_adapters_detect.py::test_prefix_classification",
         "tests/probe_relay_dir_after_a_package.py"],
        cwd=REPO, env=env, capture_output=True, text=True, timeout=300)
    assert run.returncode == 0, run.stdout[-3000:]
    assert "2 passed" in run.stdout, run.stdout[-3000:]
