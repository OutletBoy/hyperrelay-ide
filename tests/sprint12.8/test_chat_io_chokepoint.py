import json
import pytest
from server.core.chat_io import load_chat_messages, save_chat_messages

def test_load_bare_array(tmp_path):
    p = tmp_path / "c.json"; p.write_text(json.dumps([{"id": "m1"}]), encoding="utf-8")
    assert load_chat_messages(p) == (None, [{"id": "m1"}])

def test_load_wrapped(tmp_path):
    p = tmp_path / "c.json"; p.write_text(json.dumps({"chat_uuid": "u1", "messages": [{"id": "m1"}]}), encoding="utf-8")
    assert load_chat_messages(p) == ("u1", [{"id": "m1"}])

def test_load_missing_is_failsafe(tmp_path):
    assert load_chat_messages(tmp_path / "nope.json") == (None, [])

def test_load_empty_is_failsafe(tmp_path):
    p = tmp_path / "c.json"; p.write_text("   ", encoding="utf-8")
    assert load_chat_messages(p) == (None, [])

def test_load_utf8_bom_tolerated(tmp_path):
    p = tmp_path / "c.json"; p.write_bytes(b"\xef\xbb\xbf" + json.dumps([{"id": "m1"}]).encode("utf-8"))
    assert load_chat_messages(p) == (None, [{"id": "m1"}])

def test_load_malformed_nonstrict_failsafe(tmp_path):
    p = tmp_path / "c.json"; p.write_text(json.dumps({"not": "a chat"}), encoding="utf-8")
    assert load_chat_messages(p) == (None, [])

def test_load_malformed_strict_raises(tmp_path):
    p = tmp_path / "c.json"; p.write_text(json.dumps({"not": "a chat"}), encoding="utf-8")
    with pytest.raises(ValueError):
        load_chat_messages(p, strict=True)

def test_load_baddecode_strict_raises(tmp_path):
    p = tmp_path / "c.json"; p.write_text("{not json", encoding="utf-8")
    with pytest.raises(ValueError):
        load_chat_messages(p, strict=True)

def test_load_wrapped_strict_does_not_raise(tmp_path):
    p = tmp_path / "c.json"; p.write_text(json.dumps({"chat_uuid": "u1", "messages": []}), encoding="utf-8")
    assert load_chat_messages(p, strict=True) == ("u1", [])

def test_save_mints_when_uuid_none(tmp_path):
    # S1b create-mint flip: a create with uuid=None now MINTS a wrapped envelope
    # (was: stayed bare). Intent preserved -- the write lands the messages; it now
    # also carries identity.
    p = tmp_path / "c.json"; save_chat_messages(p, None, [{"id": "m1"}])
    uuid, msgs = load_chat_messages(p)
    assert isinstance(uuid, str) and len(uuid) == 32
    assert msgs == [{"id": "m1"}]
    on_disk = json.loads(p.read_text(encoding="utf-8"))
    assert on_disk["chat_uuid"] == uuid and on_disk["messages"] == [{"id": "m1"}]

def test_save_wrapped_when_uuid_present(tmp_path):
    p = tmp_path / "c.json"; save_chat_messages(p, "u1", [{"id": "m1"}])
    assert json.loads(p.read_text(encoding="utf-8")) == {"chat_uuid": "u1", "messages": [{"id": "m1"}]}

def test_save_atomic_no_tmp_left(tmp_path):
    p = tmp_path / "c.json"; save_chat_messages(p, None, [{"id": "m1"}])
    assert [f.name for f in tmp_path.iterdir()] == ["c.json"]

def test_round_trip_preserves_uuid(tmp_path):
    p = tmp_path / "c.json"; save_chat_messages(p, "u1", [{"id": "m1"}])
    uuid, msgs = load_chat_messages(p)
    save_chat_messages(p, uuid, msgs + [{"id": "m2"}])
    assert load_chat_messages(p) == ("u1", [{"id": "m1"}, {"id": "m2"}])


# --- 4.0 F1 anti-flatten guard (LA-ratified 2026-06-09) ---

def test_guard_blocks_flatten_when_disk_is_wrapped(tmp_path):
    # S1b/ADR-038: conftest arms dev/CI raise-mode, so a flatten attempt (careless
    # None over a wrapped chat) RAISES rather than silently preserving; the write
    # is refused and the on-disk uuid + messages are untouched. (Prod preserve-mode
    # is covered by test_s1b_mint.test_guard_preserves_in_prod_mode.)
    p = tmp_path / "c.json"
    save_chat_messages(p, "u1", [{"id": "m1"}])
    with pytest.raises(ValueError):
        save_chat_messages(p, None, [{"id": "m1"}, {"id": "m2"}])   # careless/future caller
    assert load_chat_messages(p) == ("u1", [{"id": "m1"}])           # refused -> uuid + msgs SURVIVE

def test_create_mints_then_rmw_preserves(tmp_path):
    # S1b flip: create MINTS (was: stayed bare); a legit RMW reads the uuid and
    # writes it back (passing None again would be a flatten attempt -> raises under
    # the conftest's dev/CI mode). Intent preserved: create + RMW lose no data.
    p = tmp_path / "c.json"
    save_chat_messages(p, None, [{"id": "m1"}])                  # create -> mint
    uuid, msgs = load_chat_messages(p)
    assert isinstance(uuid, str) and len(uuid) == 32
    save_chat_messages(p, uuid, msgs + [{"id": "m2"}])          # legit RMW threads the uuid
    assert load_chat_messages(p) == (uuid, [{"id": "m1"}, {"id": "m2"}])
