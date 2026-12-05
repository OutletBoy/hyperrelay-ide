# tests/test_portable_revert_path.py
import os
from server.engine_rebuild.portable_revert_path import to_stored, to_target, coupling_ok

ROOT = os.path.abspath(os.path.join("C:" + os.sep, "proj")) if os.name == "nt" else "/proj"


def _j(*parts):
    return os.path.join(ROOT, *parts)


def test_in_root_stores_relative_posix():
    stored, portable = to_stored(_j("src", "app.py"), ROOT)
    assert portable is True
    assert stored == "src/app.py"            # POSIX sep, no drive


def test_outside_root_stores_absolute_nonportable():
    other = os.path.abspath(os.path.join("C:" + os.sep, "other", "x.txt")) if os.name == "nt" else "/other/x.txt"
    stored, portable = to_stored(other, ROOT)
    assert portable is False
    assert os.path.isabs(stored)
    assert ".." not in stored                # never persist a ..-escape


def test_to_target_in_root_resolves_against_current_root():
    new_root = os.path.abspath(os.path.join("C:" + os.sep, "moved")) if os.name == "nt" else "/moved"
    target = to_target("src/app.py", True, new_root)
    assert target == os.path.abspath(os.path.join(new_root, "src", "app.py"))


def test_to_target_portable_escape_refused():
    # a hostile/malformed stored value that escapes the root -> None (refuse)
    assert to_target("../../etc/passwd", True, ROOT) is None


def test_to_target_nonportable_returns_absolute_in_place():
    abs_x = os.path.abspath(os.path.join("C:" + os.sep, "other", "x.txt")) if os.name == "nt" else "/other/x.txt"
    assert to_target(abs_x, False, ROOT) == abs_x


def test_coupling_ok_true_when_workspace_matches_uuid():
    chats = os.path.join("relay", "workspaces", "UUID123", "chats")
    assert coupling_ok(ROOT, "UUID123", chats) is True


def test_coupling_ok_false_on_flat_or_empty():
    assert coupling_ok(ROOT, "UUID123", os.path.join("relay", "chats")) is False  # flat startup default
    assert coupling_ok("", "UUID123", os.path.join("relay", "workspaces", "UUID123", "chats")) is False
    assert coupling_ok(ROOT, "", os.path.join("relay", "workspaces", "UUID123", "chats")) is False


from server.engine_rebuild.edit_log import FileEditRecord


def test_record_has_portable_fields_with_safe_defaults():
    r = FileEditRecord(edit_id="e", session_id="s", timestamp_iso="t",
                       path="src/app.py", operation="write", pre_content="",
                       pre_content_hash="h", post_content_hash="h2", is_create=False)
    assert r.path_portable is False          # default
    assert r.origin_project is None          # default
    r2 = FileEditRecord(edit_id="e", session_id="s", timestamp_iso="t",
                        path="src/app.py", operation="write", pre_content="",
                        pre_content_hash="h", post_content_hash="h2", is_create=False,
                        path_portable=True, origin_project=None)
    assert r2.path_portable is True


# ---- Task 2: write-side recorder threading (staging recorder) ----
import server.engine_rebuild.portable_revert_path as _P
from pathlib import Path as _Path
from server.engine_rebuild.staging import StagingArea, StagedOperation


def _root_for():
    return os.path.abspath(os.path.join("C:" + os.sep, "wsproj")) if os.name == "nt" else "/wsproj"


def test_staging_recorder_stores_relative_for_in_root(monkeypatch):
    root = _root_for()
    monkeypatch.setattr(_P, "current_root_and_uuid", lambda: (root, "UUID-WS"))
    op = StagedOperation(op_type="write", path=_Path(os.path.join(root, "src", "mod.py")),
                         backup=b"OLD", new_content=b"NEW", original_mode=None)
    rec = StagingArea._build_record_for_op("sess", op)
    assert rec is not None
    assert rec.path == "src/mod.py"
    assert rec.path_portable is True
    assert rec.origin_project is None


def test_staging_recorder_stores_absolute_for_outside_root(monkeypatch):
    root = _root_for()
    outside = os.path.abspath(os.path.join("C:" + os.sep, "elsewhere", "y.py")) if os.name == "nt" else "/elsewhere/y.py"
    monkeypatch.setattr(_P, "current_root_and_uuid", lambda: (root, "UUID-WS"))
    op = StagedOperation(op_type="write", path=_Path(outside),
                         backup=b"OLD", new_content=b"NEW", original_mode=None)
    rec = StagingArea._build_record_for_op("sess", op)
    assert rec is not None
    assert os.path.isabs(rec.path)
    assert rec.path_portable is False
    assert rec.origin_project == "UUID-WS"
