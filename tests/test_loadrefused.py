"""loadrefused: page-load scripts must not refuse, and a failed script is visible.

Plan: docs/PLANS/loop-cost-and-ops/
      2026-09-18-loadrefused-a-random-subset-of-page-load-scripts-refuses.md
Dispatch (corrected): root cause is request_queue_size=128 on master
(85d0ee76). This file verifies that fix live, then guards the complementary
HTTP/1.1 keep-alive hardening and the visible failed-script banner.

WHAT THIS RUNS AGAINST. The real server, started on an ephemeral port, so
it never shares 8080 with the person's own IDE. Exactly one listener is
asserted via the OS before any Chromium load is trusted. See
tests/lib_phone_shell_harness.py.

Run: py -m pytest tests/test_loadrefused.py -v
"""

import json
import os
import re
import socket
import subprocess
import sys
import time

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from cdp.driver import Chrome, CdpError, find_chrome  # noqa: E402
import lib_phone_shell_harness as harness            # noqa: E402


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STATIC_JS = "/js/bootstrap.js"
LOADS = 10


# ---------------------------------------------------------------- source

def _relay_handler_body(source):
    match = re.search(
        r"class\s+RelayHandler\([^)]+\):\n((?:[ \t]+.*\n|\n)+)",
        source,
    )
    assert match, "RelayHandler class not found in server.py"
    return match.group(1)


def test_relay_handler_declares_http11_protocol():
    """Operand: protocol_version = HTTP/1.1. Without it Chrome cannot reuse."""
    src = open(os.path.join(ROOT, "server.py"), encoding="utf-8").read()
    body = _relay_handler_body(src)
    match = re.search(r'protocol_version\s*=\s*"HTTP/1\.1"', body)
    assert match, "RelayHandler does not declare protocol_version = \"HTTP/1.1\""


def test_relay_handler_protocol_version_is_not_http10():
    """Negative: HTTP/1.0 alone closes every script connection."""
    src = open(os.path.join(ROOT, "server.py"), encoding="utf-8").read()
    body = _relay_handler_body(src)
    match = re.search(r'protocol_version\s*=\s*"([^"]+)"', body)
    assert match, "RelayHandler has no protocol_version assignment"
    assert match.group(1) == "HTTP/1.1", match.group(1)


# ---------------------------------------------------------------- sockets

def listening_pids(port):
    """PIDs the OS says are LISTENing on this TCP port. Windows netstat."""
    out = subprocess.check_output(["netstat", "-ano"], text=True, errors="replace")
    pids = set()
    suffix = ":%d" % port
    for line in out.splitlines():
        upper = line.upper()
        if "LISTENING" not in upper and "LISTEN" not in upper:
            continue
        parts = line.split()
        if len(parts) < 2:
            continue
        addr = parts[1]
        if addr.endswith(suffix) or addr.endswith("]" + suffix):
            try:
                pids.add(int(parts[-1]))
            except ValueError:
                continue
    return pids


def read_http_message(sock, leftover=b""):
    buf = leftover
    while b"\r\n\r\n" not in buf:
        chunk = sock.recv(4096)
        if not chunk:
            break
        buf += chunk
    if b"\r\n\r\n" not in buf:
        return None, {}, b"", b""
    head, rest = buf.split(b"\r\n\r\n", 1)
    lines = head.decode("iso-8859-1").split("\r\n")
    status = lines[0]
    headers = {}
    for line in lines[1:]:
        if ":" in line:
            key, value = line.split(":", 1)
            headers[key.strip().lower()] = value.strip()
    length = int(headers.get("content-length") or 0)
    body = rest
    while len(body) < length:
        chunk = sock.recv(min(65536, length - len(body)))
        if not chunk:
            break
        body += chunk
    extra = body[length:]
    body = body[:length]
    return status, headers, body, extra


def get_on_socket(sock, port, path):
    req = (
        "GET %s HTTP/1.1\r\n"
        "Host: 127.0.0.1:%d\r\n"
        "Connection: keep-alive\r\n"
        "\r\n" % (path, port)
    )
    sock.sendall(req.encode("ascii"))
    return read_http_message(sock)


# ---------------------------------------------------------------- live server

@pytest.fixture(scope="module")
def server():
    project = harness.make_project()
    previous = harness.point_workspace_at(project)
    instance = harness.Server(project)
    try:
        instance.start()
        yield instance
    finally:
        instance.stop()
        harness.restore_workspace(previous)
        harness.cleanup_project(project)


def test_exactly_one_process_holds_the_ephemeral_port(server):
    """The two-servers-one-port confound produces refused scripts on its own."""
    pids = listening_pids(server.port)
    assert server.proc.pid in pids, (server.proc.pid, pids, server.tail())
    assert pids == {server.proc.pid}, (
        "more than one process is LISTENing on %d: %s -- that is not this bug"
        % (server.port, pids)
    )


def test_static_js_reply_has_content_length_matching_body(server):
    """Operand: Content-Length on every static reply, equal to the body."""
    sock = socket.create_connection(("127.0.0.1", server.port), timeout=15)
    try:
        status, headers, body, _extra = get_on_socket(sock, server.port, STATIC_JS)
        assert status.startswith("HTTP/1.1 200"), status
        assert "content-length" in headers, headers
        assert int(headers["content-length"]) == len(body)
        assert len(body) > 0
    finally:
        sock.close()


def test_two_static_gets_reuse_one_tcp_connection(server):
    """Keep-alive: two GETs on one socket, both 200. Needs HTTP/1.1 AND length."""
    sock = socket.create_connection(("127.0.0.1", server.port), timeout=15)
    try:
        status1, headers1, body1, extra1 = get_on_socket(sock, server.port, STATIC_JS)
        assert status1.startswith("HTTP/1.1 200"), status1
        assert int(headers1["content-length"]) == len(body1)
        assert extra1 == b""
        status2, headers2, body2, extra2 = get_on_socket(sock, server.port, STATIC_JS)
        assert status2.startswith("HTTP/1.1 200"), status2
        assert int(headers2["content-length"]) == len(body2)
        assert body2 == body1
        assert extra2 == b""
    finally:
        sock.close()


def test_missing_static_file_closes_or_lengths_the_reply(server):
    """Negative: a 404 without length must close, or Chrome hangs on keep-alive."""
    sock = socket.create_connection(("127.0.0.1", server.port), timeout=15)
    try:
        status, headers, body, extra = get_on_socket(
            sock, server.port, "/js/no-such-loadrefused-file.js"
        )
        assert "404" in status, status
        has_len = "content-length" in headers
        closed = headers.get("connection", "").lower() == "close"
        assert has_len or closed, headers
        if has_len:
            assert int(headers["content-length"]) == len(body)
    finally:
        sock.close()


# ---------------------------------------------------------------- chromium
#
# Network.enable floods the DevTools socket with per-request events (worse
# once HTTP/1.1 keep-alive holds EventSource streams open). Chrome.send then
# starves looking for a command id. So these tests never leave Network on:
# the page's own banner for the 10-load, Fetch fail/continue for the intercept,
# then Fetch.disable before any Runtime.evaluate.


@pytest.fixture(scope="module")
def browser():
    if find_chrome() is None:
        pytest.skip("no Chromium-family browser on this machine")
    with Chrome(timeout=60.0) as chrome:
        yield chrome


def _ws_timeout(chrome, seconds):
    setter = getattr(chrome.ws, "settimeout", None)
    if setter:
        setter(seconds)


def _pump(chrome, want_id=None, until=None, block_substr=None, blocked=None, timeout=45.0):
    """Read DevTools messages, fail/continue Fetch pauses, return command result."""
    deadline = time.time() + timeout
    _ws_timeout(chrome, 0.4)
    result = None
    saw_id = want_id is None
    blocked = blocked if blocked is not None else []
    try:
        while time.time() < deadline:
            try:
                raw = json.loads(chrome.ws.recv())
            except Exception:
                if saw_id and until and until():
                    return result
                continue
            if raw.get("method") == "Fetch.requestPaused":
                params = raw.get("params") or {}
                req = params.get("request") or {}
                url = req.get("url") or ""
                rid = params.get("requestId")
                chrome._id += 1
                if block_substr and block_substr in url:
                    chrome.ws.send(json.dumps({
                        "id": chrome._id,
                        "method": "Fetch.failRequest",
                        "params": {
                            "requestId": rid,
                            "errorReason": "ConnectionRefused",
                        },
                    }))
                    blocked.append(url)
                else:
                    chrome.ws.send(json.dumps({
                        "id": chrome._id,
                        "method": "Fetch.continueRequest",
                        "params": {"requestId": rid},
                    }))
            if want_id is not None and raw.get("id") == want_id:
                if "error" in raw:
                    raise CdpError("cdp -> %s" % raw["error"])
                result = raw.get("result", {})
                saw_id = True
                if until is None:
                    return result
            if saw_id and until and until():
                return result
    finally:
        _ws_timeout(chrome, chrome.timeout)
    if saw_id and until and until():
        return result
    raise CdpError("cdp pump timed out after %.1fs (want_id=%s)" % (timeout, want_id))


def _call(chrome, method, params=None, timeout=45.0):
    chrome._id += 1
    mid = chrome._id
    chrome.ws.send(json.dumps({"id": mid, "method": method, "params": params or {}}))
    return _pump(chrome, want_id=mid, timeout=timeout)


def origin_banner_hits(chrome, origin):
    text = chrome.eval(
        "(function(){var n=document.querySelector('[data-testid=\"script-load-banner\"]');"
        "return n ? String(n.textContent||'') : '';})()"
    ) or ""
    origin = origin.rstrip("/")
    if origin in text or "/js/" in text:
        return text
    return ""


@pytest.mark.skipif(find_chrome() is None, reason="no Chromium-family browser on this machine")
def test_ten_chromium_loads_have_zero_connection_refused(server, browser):
    """Done-test 1: 10 consecutive Chromium loads, zero origin script failures."""
    refused_by_load = []
    for index in range(LOADS):
        browser.navigate(server.url)
        time.sleep(1.0)
        hit = origin_banner_hits(browser, server.url)
        if hit:
            refused_by_load.append((index + 1, hit))
    assert refused_by_load == [], refused_by_load


@pytest.mark.skipif(find_chrome() is None, reason="no Chromium-family browser on this machine")
def test_script_load_banner_absent_on_clean_load(server, browser):
    """Done-test 2 negative: a clean load does not show the banner."""
    browser.navigate(server.url)
    time.sleep(1.5)
    found = browser.eval(
        "document.querySelector('[data-testid=\"script-load-banner\"]') !== null"
    )
    assert found is False, "banner appeared on a clean load"


@pytest.mark.skipif(find_chrome() is None, reason="no Chromium-family browser on this machine")
def test_script_load_banner_appears_when_a_script_is_blocked(server, browser):
    """Done-test 2: intercept one local script URL and the banner appears."""
    _call(browser, "Fetch.enable", {"patterns": [{"urlPattern": "*"}]})
    try:
        browser._id += 1
        mid = browser._id
        browser.ws.send(json.dumps({
            "id": mid,
            "method": "Page.navigate",
            "params": {"url": server.url},
        }))

        blocked = []
        _pump(
            browser,
            want_id=mid,
            until=lambda: len(blocked) >= 1,
            block_substr="/js/bootstrap.js",
            blocked=blocked,
            timeout=30.0,
        )
        assert blocked, "Fetch never saw /js/bootstrap.js"
        _call(browser, "Fetch.disable")
        browser.wait_for(
            "document.querySelector('[data-testid=\"script-load-banner\"]') !== null",
            timeout=45,
        )
        text = browser.eval(
            "(function(){var n=document.querySelector('[data-testid=\"script-load-banner\"]');"
            "return n ? String(n.textContent||'') : '';})()"
        )
        assert "bootstrap.js" in text
        assert "failed to load" in text.lower()
    finally:
        try:
            _call(browser, "Fetch.disable", timeout=10.0)
        except Exception:
            pass

