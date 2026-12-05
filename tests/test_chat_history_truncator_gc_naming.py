"""Task-0: .fork-backup sidecars embed the immutable chat_uuid for chat-scoped GC."""
import json
from pathlib import Path
from server.engine_rebuild import chat_history_truncator as T


def _write_chat(p: Path, chat_uuid, msgs):
    # Wrapped envelope when chat_uuid given; bare list when None (pre-mint).
    if chat_uuid is None:
        p.write_text(json.dumps(msgs), encoding="utf-8")
    else:
        p.write_text(json.dumps({"chat_uuid": chat_uuid, "messages": msgs}), encoding="utf-8")


def test_sidecar_name_embeds_chat_uuid(tmp_path):
    chat = tmp_path / "My Chat.json"
    uuid = "a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4"
    _write_chat(chat, uuid, [{"id": "m0"}, {"id": "m1"}, {"id": "m2"}])
    res = T.truncate(str(chat), retain_through_index=0)
    backup = Path(res["backup_path"])
    assert backup.name.startswith(f".fork-backup-{uuid}-")
    assert backup.name.endswith(".json")
    assert backup.exists()


def test_sidecar_name_falls_back_to_legacy_when_uuid_none(tmp_path):
    # Pre-mint bare chat (no envelope uuid) -> legacy timestamp-only name (S7b sweeps it).
    chat = tmp_path / "Bare Chat.json"
    _write_chat(chat, None, [{"id": "m0"}, {"id": "m1"}])
    res = T.truncate(str(chat), retain_through_index=0)
    name = Path(res["backup_path"]).name
    assert name.startswith(".fork-backup-")
    assert "-None-" not in name           # never the literal string "None"
    # legacy shape: exactly one segment after the prefix (the timestamp)
    assert name[len(".fork-backup-"):].count("-") == 0
