"""A save over a file another request is reading (nightlyred-phone).

On Windows os.replace onto a file that is open for reading fails with WinError 5
for as long as the reader holds it. The phone send test lost a user message this
way ("Failed to save user message: [WinError 5] Access is denied") while the page
polled the chat. server/core/file_replace.py waits out the reader; a hold that
outlasts the wait still raises, so a save never fails silently.

Guide: docs/Master-Project-Guide/rebuild/architecture/directory-structure.md
"""
import os
import sys
import threading
import time

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from server import chatsync, chatsync_steer_inbox  # noqa: E402
from server.core import chat_io  # noqa: E402
from server.core.chat_io import load_chat_messages, save_chat_messages  # noqa: E402
from server.core.file_replace import replace_waiting_for_readers  # noqa: E402

windows_only = pytest.mark.skipif(os.name != "nt", reason="POSIX replaces over an open file")


def _hold_open(path, seconds):
    opened = threading.Event()

    def reader():
        with open(path, "rb"):
            opened.set()
            time.sleep(seconds)

    thread = threading.Thread(target=reader)
    thread.start()
    assert opened.wait(2)
    return thread


@windows_only
def test_a_chat_save_lands_while_a_reader_holds_the_chat_for_a_moment(tmp_path):
    path = str(tmp_path / "c.json")
    save_chat_messages(path, "u-1", [{"id": "a", "message": "first"}])
    reader = _hold_open(path, 0.06)
    save_chat_messages(path, "u-1", [{"id": "a", "message": "second"}])
    reader.join()
    assert load_chat_messages(path) == ("u-1", [{"id": "a", "message": "second"}])
    assert [n for n in os.listdir(tmp_path) if n.endswith(".tmp")] == []


@windows_only
def test_a_hold_that_outlasts_the_wait_still_fails_loudly(tmp_path):
    dst = tmp_path / "d.json"
    dst.write_text("old")
    src = tmp_path / "s.tmp"
    src.write_text("new")
    reader = _hold_open(str(dst), 0.5)
    try:
        with pytest.raises(PermissionError):
            replace_waiting_for_readers(str(src), str(dst), attempts=3, step=0.01)
    finally:
        reader.join()
    assert dst.read_text() == "old"


def test_every_send_path_write_uses_the_waiting_replace():
    # the three files a send writes: the chat, the event log, the steer inbox
    for module in (chat_io, chatsync, chatsync_steer_inbox):
        source = open(module.__file__, encoding="utf-8").read()
        assert "replace_waiting_for_readers(" in source, module.__name__
        assert "os.replace(" not in source, module.__name__
