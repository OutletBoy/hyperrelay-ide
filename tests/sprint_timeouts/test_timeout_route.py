"""The settings route: /api/engine-rebuild/tool-timeouts.

The route is the ONLY write path to the user's ceilings, so its merge logic is
tested directly (``_apply_tool_timeout_change``) rather than through an HTTP
round trip -- the handler wrapper around it is two lines of plumbing, and the
decisions all live in the merge.

The property under test throughout: THREE INTENTS, THREE FIELDS. Set a number,
remove the limit, or go back to the default. None of them is expressible as a
value of another -- which is what keeps "no limit" from being something a user
reaches by typing.
"""
import pytest

from server.engine_rebuild.timeout_config import (
    NO_LIMIT, entry_for, load_timeout_overrides, save_timeout_overrides,
)
from server.routes.engine_rebuild import _apply_tool_timeout_change as apply_change


def test_setting_a_number_persists_and_is_reported_back(tmp_path):
    status, body = apply_change({"key": "repl", "seconds": 600}, str(tmp_path))
    assert status == 200
    assert load_timeout_overrides(str(tmp_path)) == {"repl": 600}
    row = next(r for r in body["timeouts"] if r["key"] == "repl")
    assert row["seconds"] == 600 and row["source"] == "user" and row["no_limit"] is False


def test_no_limit_is_its_own_field_not_a_number(tmp_path):
    status, body = apply_change({"key": "bash", "no_limit": True}, str(tmp_path))
    assert status == 200
    assert load_timeout_overrides(str(tmp_path)) == {"bash": NO_LIMIT}
    row = next(r for r in body["timeouts"] if r["key"] == "bash")
    assert row["no_limit"] is True and row["seconds"] is None


def test_reset_removes_the_row_and_tracks_the_shipped_default(tmp_path):
    apply_change({"key": "repl", "seconds": 600}, str(tmp_path))
    status, body = apply_change({"key": "repl", "reset": True}, str(tmp_path))
    assert status == 200
    assert load_timeout_overrides(str(tmp_path)) == {}
    row = next(r for r in body["timeouts"] if r["key"] == "repl")
    assert row["source"] == "default"
    assert row["seconds"] == entry_for("repl").default_timeout_seconds


def test_one_row_changes_without_disturbing_its_siblings(tmp_path):
    apply_change({"key": "repl", "seconds": 600}, str(tmp_path))
    apply_change({"key": "bash", "no_limit": True}, str(tmp_path))
    apply_change({"key": "repl", "seconds": 700}, str(tmp_path))
    assert load_timeout_overrides(str(tmp_path)) == {"repl": 700, "bash": NO_LIMIT}


def test_unknown_key_is_rejected(tmp_path):
    status, body = apply_change({"key": "not_a_real_entry", "seconds": 60}, str(tmp_path))
    assert status == 400
    assert body["error"] == "unknown_timeout_key"
    assert load_timeout_overrides(str(tmp_path)) == {}


@pytest.mark.parametrize("bad", [0, -1, -0.5, "600", None, True, False, [], {}])
def test_a_non_positive_or_non_numeric_value_is_rejected(bad, tmp_path):
    """Zero and negatives are garbage, NOT a clever spelling of 'no limit'. If
    either were accepted as unbounded, a mistyped ceiling would silently become
    a run that never ends -- the single worst outcome this surface could produce."""
    status, body = apply_change({"key": "repl", "seconds": bad}, str(tmp_path))
    assert status == 400, f"{bad!r} was accepted"
    assert body["error"] == "seconds_must_be_a_positive_number"
    assert load_timeout_overrides(str(tmp_path)) == {}


def test_a_huge_number_is_accepted_as_a_number_not_as_unbounded(tmp_path):
    status, _ = apply_change({"key": "repl", "seconds": 99999999}, str(tmp_path))
    assert status == 200
    assert load_timeout_overrides(str(tmp_path)) == {"repl": 99999999}


def test_missing_key_is_rejected(tmp_path):
    status, body = apply_change({"seconds": 60}, str(tmp_path))
    assert status == 400
    assert body["error"] == "unknown_timeout_key"


def test_get_body_reports_every_registry_row(tmp_path):
    from server.engine_rebuild.timeout_config import TIMEOUT_ENTRIES, effective_timeouts
    rows = effective_timeouts(str(tmp_path))
    assert {r["key"] for r in rows} == {e.key for e in TIMEOUT_ENTRIES}
    assert all(r["source"] == "default" for r in rows)


def test_a_corrupt_config_does_not_break_the_route(tmp_path):
    """The panel must still render, and a subsequent write must still land, on
    top of a file somebody edited by hand into nonsense."""
    from server.engine_rebuild import timeout_config as tc
    (tmp_path / tc._CONFIG_FILENAME).write_text("}{ nonsense", encoding="utf-8")
    status, body = apply_change({"key": "repl", "seconds": 600}, str(tmp_path))
    assert status == 200
    assert load_timeout_overrides(str(tmp_path)) == {"repl": 600}
