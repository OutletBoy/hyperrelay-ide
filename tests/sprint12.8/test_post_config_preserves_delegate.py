import inspect

from server.routes import settings
from server.routes.settings import _preserve_delegate_setting


def test_full_save_does_not_clobber_ondisk_delegate():
    # The Save-clobber path: a stale aiConfig (empty delegate) must NOT overwrite
    # the on-disk value the dedicated endpoint just wrote.
    data = {"web_search": {"delegate_agent_id": ""}, "tools": {"terminal_enabled": True}}
    on_disk = {"web_search": {"delegate_agent_id": "opus"}}
    out = _preserve_delegate_setting(data, on_disk)
    assert out["web_search"]["delegate_agent_id"] == "opus"   # preserved
    assert out["tools"]["terminal_enabled"] is True            # other fields untouched


def test_payload_without_web_search_restores_from_disk():
    data = {"tools": {"terminal_enabled": False}}
    on_disk = {"web_search": {"delegate_agent_id": "gem"}}
    out = _preserve_delegate_setting(data, on_disk)
    assert out["web_search"]["delegate_agent_id"] == "gem"
    assert out["tools"]["terminal_enabled"] is False


def test_cleared_delegate_is_preserved():
    # User cleared via the dedicated endpoint ("" on disk); a full save keeps it
    # cleared, not resurrecting a stale value.
    data = {"web_search": {"delegate_agent_id": "stale"}}
    on_disk = {"web_search": {"delegate_agent_id": ""}}
    out = _preserve_delegate_setting(data, on_disk)
    assert out["web_search"]["delegate_agent_id"] == ""


def test_no_ondisk_web_search_is_noop():
    # Nothing authoritative on disk -> the payload stands; other keys intact.
    data = {"web_search": {"delegate_agent_id": "x"}, "k": 1}
    on_disk = {"k": 0}
    out = _preserve_delegate_setting(data, on_disk)
    assert out["web_search"]["delegate_agent_id"] == "x"
    assert out["k"] == 1


def test_post_config_wires_the_preserve_call():
    # Structural tripwire: removing the call from _post_config re-opens DEFECT-1
    # even with the helper intact -> this FAILS, catching the un-wiring mutant.
    src = inspect.getsource(settings._post_config)
    assert "_preserve_delegate_setting(" in src, (
        "_post_config MUST call _preserve_delegate_setting, else a full-config "
        "Save clobbers the dedicated-endpoint delegate (DEFECT-1 regression)")
