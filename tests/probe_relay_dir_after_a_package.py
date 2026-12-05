"""Probe for tests/test_hermetic_relay_dir_stays_in_its_package.py -- not a test
file on its own (no test_ prefix, so plain collection skips it). That test runs
it in a child pytest AFTER a tests/sprint_epic_b test, the order that leaked."""
import os


def test_the_relay_dir_is_not_the_packages_hermetic_one():
    assert "hr-hermetic-relay-" not in os.environ.get("HYPERRELAY_RELAY_DIR", "")
