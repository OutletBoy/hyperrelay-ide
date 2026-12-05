"""pytest surface for wake_hook (grokwake).

Mirrors the selftest contract under tools/cc-relay/tests/wake_hook.py so the
repo-root check line `py -m pytest tests/ -k wake_hook` collects these.
No real network. Obvious fake secrets only.
"""
import io
import json
import socket
import sys
import tempfile
import urllib.error
from pathlib import Path

import pytest

RELAY = Path(__file__).resolve().parents[1] / "tools" / "cc-relay"
if str(RELAY) not in sys.path:
    sys.path.insert(0, str(RELAY))

from lib import config as configlib  # noqa: E402
from lib import wake_hook as wakehooklib  # noqa: E402


FAKE_URL = "https://webhook.example.test/knock/FAKE"
FAKE_KEY = "fake-webhook-key-TESTONLY-not-real"
FAKE_HEADER = "X-Sender-Key"

SCRUB_URL = "https://hookscrub.example.test/knock/UNIQUE-TESTONLY"
SCRUB_HEADER = "X-Hookscrub-Test-Header"
SCRUB_KEY = "deadbeefcafebabe0123testonly"


class _FakeResponse(object):
    def __init__(self, status=200, body=b"ok"):
        self.status = status
        self._body = body

    def read(self):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class _FakeUrlopen(object):
    def __init__(self, behavior="ok", status=200):
        self.behavior = behavior
        self.status = status
        self.calls = []

    def __call__(self, req, timeout=None, context=None):
        self.calls.append({"req": req, "timeout": timeout})
        if self.behavior == "ok":
            return _FakeResponse(status=self.status)
        if self.behavior == "unreachable":
            raise urllib.error.URLError("nodename nor servname provided")
        if self.behavior == "timeout":
            raise urllib.error.URLError(socket.timeout("timed out"))
        if self.behavior == "http":
            raise urllib.error.HTTPError(
                FAKE_URL, self.status, "err", {}, io.BytesIO(b""))
        raise AssertionError("unknown behavior %r" % self.behavior)


class _Cfg(object):
    def __init__(self, project_root, runtime_dir):
        self.project_root = Path(project_root).resolve()
        self.runtime_dir = Path(runtime_dir).resolve()


class _Roster(object):
    def __init__(self, seats):
        self._seats = seats

    def seat(self, name):
        return self._seats.get(name)


def _secret(cfg, seat="GROK-LEAD", url=FAKE_URL, header=FAKE_HEADER,
            key=FAKE_KEY):
    secrets = Path(cfg.runtime_dir) / "secrets"
    secrets.mkdir(parents=True, exist_ok=True)
    path = secrets / ("%s.webhook.json" % seat)
    path.write_text(json.dumps({
        "url": url, "header": header, "key": key
    }), encoding="ascii")
    return path


def _scrub_secret(cfg, seat="GROK-LEAD"):
    return _secret(cfg, seat, url=SCRUB_URL, header=SCRUB_HEADER, key=SCRUB_KEY)


@pytest.fixture
def outside_cfg(tmp_path):
    project = tmp_path / "proj"
    project.mkdir()
    runtime = tmp_path / "rt"
    runtime.mkdir()
    return _Cfg(project, runtime)


def test_knock_fires_for_seat_with_wake_hook(outside_cfg):
    _secret(outside_cfg)
    roster = _Roster({"GROK-LEAD": {"wake_hook": "webhook"}})
    transport = _FakeUrlopen("ok")
    event = wakehooklib.knock(
        outside_cfg, roster, "GROK-LEAD", "msg-000042", urlopen=transport)
    assert event["type"] == "wake_hook_sent"
    assert len(transport.calls) == 1
    body = json.loads(transport.calls[0]["req"].data.decode("ascii"))
    assert body == {
        "seat": "GROK-LEAD",
        "msg_id": "msg-000042",
        "loop": configlib.project_slug(outside_cfg.project_root),
    }


def test_knock_does_not_fire_without_wake_hook(outside_cfg):
    _secret(outside_cfg)
    roster = _Roster({"GROK-LEAD": {"wake": "polled"}})
    transport = _FakeUrlopen("ok")
    event = wakehooklib.knock(
        outside_cfg, roster, "GROK-LEAD", "msg-000042", urlopen=transport)
    assert event is None
    assert transport.calls == []


@pytest.mark.parametrize("behavior,status,needle", [
    ("missing", None, "secret"),
    ("unreachable", None, None),
    ("http", 404, "404"),
    ("http", 503, "503"),
    ("timeout", None, None),
])
def test_failure_modes_return_failed(outside_cfg, behavior, status, needle):
    if behavior != "missing":
        _secret(outside_cfg)
    roster = _Roster({"GROK-LEAD": {"wake_hook": "webhook"}})
    if behavior == "missing":
        transport = _FakeUrlopen("ok")
    elif behavior == "http":
        transport = _FakeUrlopen("http", status=status)
    else:
        transport = _FakeUrlopen(behavior)
    event = wakehooklib.knock(
        outside_cfg, roster, "GROK-LEAD", "msg-000042", urlopen=transport)
    assert event["type"] == "wake_hook_failed"
    if needle:
        assert needle in event["reason"].lower()


def test_loader_refuses_secrets_path_inside_repo(tmp_path):
    project = tmp_path / "proj"
    project.mkdir()
    runtime = project / "runtime-inside"
    runtime.mkdir()
    cfg = _Cfg(project, runtime)
    _secret(cfg)
    with pytest.raises(wakehooklib.SecretError) as caught:
        wakehooklib.load_secret(cfg, "GROK-LEAD")
    assert "inside" in str(caught.value).lower()


def test_key_never_appears_in_emitted_event(outside_cfg):
    _secret(outside_cfg)
    roster = _Roster({"GROK-LEAD": {"wake_hook": "webhook"}})

    def leaky(req, timeout=None, context=None):
        raise urllib.error.URLError("refused while using key=%s" % FAKE_KEY)

    event = wakehooklib.knock(
        outside_cfg, roster, "GROK-LEAD", "msg-000042", urlopen=leaky)
    assert event["type"] == "wake_hook_failed"
    assert FAKE_KEY not in json.dumps(event)
    assert wakehooklib.REDACT_MARKER in event["reason"]


def test_redact_scrubs_key_in_a_different_case():
    out = wakehooklib.redact("leak %s" % SCRUB_KEY.upper(), key=SCRUB_KEY)
    assert SCRUB_KEY not in out
    assert SCRUB_KEY.upper() not in out
    assert wakehooklib.REDACT_MARKER in out


def test_uppercase_key_in_header_validation_error_is_scrubbed(outside_cfg):
    _scrub_secret(outside_cfg)
    roster = _Roster({"GROK-LEAD": {"wake_hook": "webhook"}})

    def boom(req, timeout=None, context=None):
        line = "%s: %s" % (SCRUB_HEADER, SCRUB_KEY.upper())
        raise ValueError("Invalid header name %r" % line)

    event = wakehooklib.knock(
        outside_cfg, roster, "GROK-LEAD", "msg-003038", urlopen=boom)
    assert event["type"] == "wake_hook_failed"
    blob = json.dumps(event).lower()
    assert SCRUB_KEY.lower() not in blob
    assert wakehooklib.REDACT_MARKER in event["reason"]
    assert "ValueError" in event["reason"]


def test_bearer_form_with_different_case_is_scrubbed(outside_cfg):
    _scrub_secret(outside_cfg)
    roster = _Roster({"GROK-LEAD": {"wake_hook": "webhook"}})

    def boom(req, timeout=None, context=None):
        raise ValueError("rejected Bearer %s" % SCRUB_KEY.upper())

    event = wakehooklib.knock(
        outside_cfg, roster, "GROK-LEAD", "msg-003038", urlopen=boom)
    assert event["type"] == "wake_hook_failed"
    assert SCRUB_KEY.lower() not in json.dumps(event).lower()
    assert wakehooklib.REDACT_MARKER in event["reason"]


def test_full_header_line_with_different_case_is_scrubbed(outside_cfg):
    _scrub_secret(outside_cfg)
    roster = _Roster({"GROK-LEAD": {"wake_hook": "webhook"}})

    def boom(req, timeout=None, context=None):
        line = "%s: %s" % (SCRUB_HEADER, SCRUB_KEY.upper())
        raise ValueError("while sending %s" % line)

    event = wakehooklib.knock(
        outside_cfg, roster, "GROK-LEAD", "msg-003038", urlopen=boom)
    assert event["type"] == "wake_hook_failed"
    assert SCRUB_KEY.lower() not in json.dumps(event).lower()
    assert wakehooklib.REDACT_MARKER in event["reason"]


def test_url_value_in_failure_reason_is_scrubbed(outside_cfg):
    _scrub_secret(outside_cfg)
    roster = _Roster({"GROK-LEAD": {"wake_hook": "webhook"}})

    def boom(req, timeout=None, context=None):
        raise ValueError("failed contacting %s" % SCRUB_URL.upper())

    event = wakehooklib.knock(
        outside_cfg, roster, "GROK-LEAD", "msg-003038", urlopen=boom)
    assert event["type"] == "wake_hook_failed"
    assert SCRUB_URL.lower() not in event["reason"].lower()
    assert wakehooklib.REDACT_MARKER in event["reason"]


def test_header_name_value_in_failure_reason_is_scrubbed(outside_cfg):
    _scrub_secret(outside_cfg)
    roster = _Roster({"GROK-LEAD": {"wake_hook": "webhook"}})

    def boom(req, timeout=None, context=None):
        raise ValueError("Invalid header name %r" % SCRUB_HEADER.upper())

    event = wakehooklib.knock(
        outside_cfg, roster, "GROK-LEAD", "msg-003038", urlopen=boom)
    assert event["type"] == "wake_hook_failed"
    assert SCRUB_HEADER.lower() not in event["reason"].lower()
    assert wakehooklib.REDACT_MARKER in event["reason"]


def test_reason_without_secret_is_unchanged(outside_cfg):
    _scrub_secret(outside_cfg)
    roster = _Roster({"GROK-LEAD": {"wake_hook": "webhook"}})
    control = "connection reset by peer -- no-secret-control"

    def boom(req, timeout=None, context=None):
        raise OSError(control)

    event = wakehooklib.knock(
        outside_cfg, roster, "GROK-LEAD", "msg-003038", urlopen=boom)
    assert event["type"] == "wake_hook_failed"
    assert control in event["reason"]
    assert wakehooklib.REDACT_MARKER not in event["reason"]
    assert SCRUB_KEY not in event["reason"]


def test_successful_knock_has_no_reason_field(outside_cfg):
    _scrub_secret(outside_cfg)
    roster = _Roster({"GROK-LEAD": {"wake_hook": "webhook"}})
    transport = _FakeUrlopen("ok")
    event = wakehooklib.knock(
        outside_cfg, roster, "GROK-LEAD", "msg-003038", urlopen=transport)
    assert event["type"] == "wake_hook_sent"
    assert "reason" not in event


def test_failed_reason_omits_request_headers_when_exc_omits_them(outside_cfg):
    _scrub_secret(outside_cfg)
    roster = _Roster({"GROK-LEAD": {"wake_hook": "webhook"}})

    def boom(req, timeout=None, context=None):
        raise RuntimeError("transport exploded")

    event = wakehooklib.knock(
        outside_cfg, roster, "GROK-LEAD", "msg-003038", urlopen=boom)
    reason = event["reason"]
    assert event["type"] == "wake_hook_failed"
    assert "RuntimeError" in reason
    assert "transport exploded" in reason
    assert SCRUB_KEY not in reason
    assert SCRUB_HEADER not in reason
    assert SCRUB_URL not in reason


def test_knock_never_raises_when_redact_raises(outside_cfg, monkeypatch):
    """redact raising in the failure path must not escape knock()."""
    from lib import api_keys as apikeyslib
    from lib import keyvault as keyvaultlib

    _secret(outside_cfg)
    roster = _Roster({"GROK-LEAD": {"wake_hook": "webhook"}})

    def boom(text, project_root=None):
        raise keyvaultlib.VaultError("encrypted vault load failed (test)")

    monkeypatch.setattr(apikeyslib, "redact", boom)
    transport = _FakeUrlopen("unreachable")
    event = wakehooklib.knock(
        outside_cfg, roster, "GROK-LEAD", "msg-000042", urlopen=transport)
    assert event["type"] == "wake_hook_failed"
    assert event["reason"] == "<redacted>"
