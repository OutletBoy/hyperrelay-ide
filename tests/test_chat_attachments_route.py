"""dropmention -- a file dropped from the computer is saved inside the project.

Plan: docs/PLANS/done/ide-phone/2026-09-22-dropmention-a-dropped-file-lands-where-you-drop-it.md
(D4 and the Owner note: the saved copy stays inside the chat's attachments
folder; a file named ``../../x`` proves it cannot climb out).

The browser hands the page a dropped file's CONTENTS, never its place on disk,
so the IDE keeps a copy under ``<project>/.pinpals/chat-attachments/`` and the
chat mention points at that copy. These tests drive the saving function
directly; the real HTTP route is driven through the running server in
tests/test_composer_image_drop.py.

Run: py -m pytest tests/test_chat_attachments_route.py -v
"""
import os
import re
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from server.routes import chat_attachments as ca  # noqa: E402
import server.file_context as file_context  # noqa: E402

SAFE = re.compile(r"^[A-Za-z0-9_.\-]+$")


def _folder(root):
    return os.path.join(root, ".pinpals", "chat-attachments")


def _inside(root, rel):
    folder = os.path.realpath(_folder(root))
    full = os.path.realpath(os.path.join(root, rel))
    return full.startswith(folder + os.sep)


def test_saved_copy_lands_in_the_attachments_folder(tmp_path):
    rel = ca.save_dropped_file(str(tmp_path), "notes.txt", b"hello")
    assert rel == ".pinpals/chat-attachments/notes.txt"
    with open(os.path.join(str(tmp_path), rel), "rb") as handle:
        assert handle.read() == b"hello"


@pytest.mark.parametrize("name", [
    "../../x",
    "..\\..\\x",
    "../../../../../../etc/passwd",
    "C:\\Windows\\evil.txt",
    "/etc/evil.txt",
    "sub/../../x",
])
def test_a_name_that_climbs_cannot_leave_the_folder(tmp_path, name):
    root = tmp_path / "project"
    root.mkdir()
    rel = ca.save_dropped_file(str(root), name, b"payload")
    assert _inside(str(root), rel), "%r was saved outside the folder as %r" % (name, rel)
    # Nothing was written beside or above the project.
    assert sorted(os.listdir(str(tmp_path))) == ["project"]
    assert sorted(os.listdir(str(root))) == [".pinpals"]
    assert "/" not in rel[len(".pinpals/chat-attachments/"):]


@pytest.mark.parametrize("name,expected", [
    ("../../x", "x"),
    ("my notes (1).txt", "my-notes-1.txt"),
    ("..", "dropped-file"),
    ("", "dropped-file"),
    (".env", "env"),
    ("report.final.PDF", "report.final.PDF"),
])
def test_the_saved_name_is_one_a_mention_can_carry(name, expected):
    got = ca.safe_attachment_name(name)
    assert got == expected
    # The mention reader (server/file_context.py) takes [A-Za-z0-9_\-./].
    assert SAFE.match(got)


def test_a_second_file_with_the_same_name_does_not_overwrite(tmp_path):
    first = ca.save_dropped_file(str(tmp_path), "notes.txt", b"one")
    second = ca.save_dropped_file(str(tmp_path), "notes.txt", b"two")
    assert first != second
    assert second == ".pinpals/chat-attachments/notes-2.txt"
    with open(os.path.join(str(tmp_path), first), "rb") as handle:
        assert handle.read() == b"one"


def test_a_file_past_the_size_limit_is_refused(tmp_path):
    with pytest.raises(ValueError):
        ca.save_dropped_file(str(tmp_path), "big.bin", b"x" * (ca.MAX_DROP_BYTES + 1))
    assert not os.path.exists(_folder(str(tmp_path)))


def test_no_project_open_is_refused(tmp_path):
    with pytest.raises(ValueError):
        ca.save_dropped_file(str(tmp_path / "missing"), "a.txt", b"a")


def test_the_mention_reaches_the_model_with_the_file(tmp_path, monkeypatch):
    """The sent message carries the file: the @-mention expands to its contents."""
    rel = ca.save_dropped_file(str(tmp_path), "notes.txt", b"drop-mention-marker-91c")
    monkeypatch.setattr(file_context, "get_active_project_root", lambda: str(tmp_path))
    _msg, context = file_context.build_file_context("look at @%s please" % rel)
    assert "drop-mention-marker-91c" in context
    assert "START FILE: %s" % rel in context


def test_the_route_is_registered_for_post():
    from server import routes
    rows = [prefix for prefix, module in routes._POST_DISPATCH if module is ca]
    assert rows == ["/api/chat-attachments"]
