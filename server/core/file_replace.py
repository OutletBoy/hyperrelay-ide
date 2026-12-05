"""file_replace.py -- os.replace that waits out a reader on Windows.

Python opens files without FILE_SHARE_DELETE on Windows, so while any thread or
process holds the destination open (a GET reading the chat, a search indexer, a
virus scanner), os.replace onto it fails with PermissionError (WinError 5). The
hold lasts milliseconds, so a short bounded wait lets the save land; a denial
that outlasts the wait is real and raises, so a write never fails silently.

Callers: server/core/chat_io.py (chat files), server/chatsync.py and
server/chatsync_steer_inbox.py (their sidecars) -- the three writes a send makes.
"""
from __future__ import annotations

import os
import time

# 8 tries, 20 ms more each time: about 0.7 s in all before the error is real.
ATTEMPTS = 8
STEP_SECONDS = 0.02


def replace_waiting_for_readers(src: str, dst: str, attempts: int = ATTEMPTS,
                                step: float = STEP_SECONDS) -> None:
    """``os.replace(src, dst)``, retrying only PermissionError, up to *attempts*."""
    for attempt in range(attempts):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if attempt == attempts - 1:
                raise
            time.sleep(step * (attempt + 1))
