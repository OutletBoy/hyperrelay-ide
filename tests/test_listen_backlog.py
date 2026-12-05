"""Regression (2026-09-18): a page load lost 35 consecutive scripts to
ERR_CONNECTION_REFUSED because both HTTP servers ran on socketserver's
default listen backlog of 5. Every server class the IDE binds must declare a
backlog that absorbs one page's burst. Read from source, not by importing
server.py (which binds a port at import-adjacent module level)."""
import os
import re

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MIN_BACKLOG = 64


def _classes_with_backlog(source):
    found = {}
    for match in re.finditer(
            r"class\s+(\w+)\([^)]*ThreadingMixIn[^)]*HTTPServer\):\n((?:[ \t]+.*\n|\n)+)",
            source):
        name, body = match.group(1), match.group(2)
        size = re.search(r"request_queue_size\s*=\s*(\d+)", body)
        found[name] = int(size.group(1)) if size else None
    return found


def test_main_server_declares_a_page_sized_backlog():
    src = open(os.path.join(ROOT, "server.py"), encoding="utf-8").read()
    found = _classes_with_backlog(src)
    assert "ThreadingHTTPServer" in found, found
    assert (found["ThreadingHTTPServer"] or 0) >= MIN_BACKLOG, found


def test_phone_mode_server_declares_a_page_sized_backlog():
    src = open(os.path.join(ROOT, "server", "phonemode.py"), encoding="utf-8").read()
    found = _classes_with_backlog(src)
    assert "_PhoneModeServer" in found, found
    assert (found["_PhoneModeServer"] or 0) >= MIN_BACKLOG, found
