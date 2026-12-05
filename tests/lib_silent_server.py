"""A local provider stand-in for the Stop tests (stopkill-b).

Plan: docs/PLANS/ide-chat-experience/2026-10-29-stopkill-b-stop-closes-every-side-call.md

``SilentServer`` listens on 127.0.0.1 (TLS with a throwaway certificate, or
plain HTTP), reads one request and then either says nothing -- a model still
working on its answer -- or answers at once with a fixed reply. It records
when the client's connection went, so a test can assert that a Stop closed
it within a second. Nothing here leaves this machine.

``tls_env(monkeypatch)`` makes a certificate and points every client the code
builds (httpx, and the SDKs on top of it) at it, with proxies off.
"""
from __future__ import annotations

import contextlib
import datetime
import ipaddress
import os
import select
import socket
import ssl
import tempfile
import threading
import time
from typing import Optional

#: How long the silent server waits before it gives up on its own.
SILENT_S = 8.0

_PROXY_VARS = ("HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy", "ALL_PROXY", "all_proxy")

_CERT: Optional[tuple] = None


def _make_cert() -> tuple:
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "127.0.0.1")])
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name)
            .public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now - datetime.timedelta(minutes=5))
            .not_valid_after(now + datetime.timedelta(hours=2))
            .add_extension(x509.SubjectAlternativeName(
                [x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]), critical=False)
            .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
            .sign(key, hashes.SHA256()))
    folder = tempfile.mkdtemp(prefix="silentsrv-")
    c, k = os.path.join(folder, "cert.pem"), os.path.join(folder, "key.pem")
    with open(c, "wb") as f:
        f.write(cert.public_bytes(serialization.Encoding.PEM))
    with open(k, "wb") as f:
        f.write(key.private_bytes(serialization.Encoding.PEM,
                                  serialization.PrivateFormat.TraditionalOpenSSL,
                                  serialization.NoEncryption()))
    return c, k


def cert() -> tuple:
    """The (cert, key) paths, made once per run."""
    global _CERT
    if _CERT is None or not os.path.exists(_CERT[0]):
        _CERT = _make_cert()
    return _CERT


def tls_env(monkeypatch) -> tuple:
    """Trust the local certificate and turn proxies off, for this test only."""
    pair = cert()
    monkeypatch.setenv("SSL_CERT_FILE", pair[0])
    for name in _PROXY_VARS:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")
    monkeypatch.setenv("no_proxy", "127.0.0.1,localhost")
    return pair


def http_reply(body: bytes, content_type: str = "application/json") -> bytes:
    return (b"HTTP/1.1 200 OK\r\nContent-Type: " + content_type.encode()
            + b"\r\nContent-Length: " + str(len(body)).encode()
            + b"\r\nConnection: close\r\n\r\n" + body)


class SilentServer:
    """One connection. *reply* None: read the request, then say nothing until
    the client goes (``gone_at``) or ``SILENT_S`` passes. *reply* bytes: send
    them at once after the request."""

    def __init__(self, tls: bool = True, reply: Optional[bytes] = None,
                 total: float = SILENT_S) -> None:
        self.tls = tls
        self.reply = reply
        self.total = total
        self.accepted = threading.Event()
        self.got_request = threading.Event()
        self.finished = threading.Event()
        self.gone_at: Optional[float] = None
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(4)
        self.sock.settimeout(total)
        self.port = self.sock.getsockname()[1]
        self.thread = threading.Thread(target=self._run, name="silent-server", daemon=True)
        self.thread.start()

    @property
    def base(self) -> str:
        return "%s://127.0.0.1:%d" % ("https" if self.tls else "http", self.port)

    def _read_request(self, conn) -> None:
        buf = b""
        while b"\r\n\r\n" not in buf:
            chunk = conn.recv(65536)
            if not chunk:
                raise ConnectionAbortedError("gone before the request")
            buf += chunk
        self.got_request.set()

    def _watch(self, conn) -> None:
        """"Gone" is the TCP connection ending (FIN or reset), seen on the raw
        socket. A TLS close_notify alone is NOT gone: a client that sends one
        and keeps the socket open (aiohttp waiting for the peer's reply) has
        not let go of the connection."""
        end = time.monotonic() + self.total
        while time.monotonic() < end:
            if not select.select([conn], [], [], 0.02)[0]:
                continue
            if not socket.socket.recv(conn, 4096, socket.MSG_PEEK):
                raise ConnectionAbortedError("gone")       # FIN
            with contextlib.suppress(ssl.SSLError, OSError):
                conn.recv(65536)            # body / TLS close_notify: read and ignore
                continue
            raise ConnectionAbortedError("gone")           # reset while reading

    def _run(self) -> None:
        conn = None
        try:
            raw, _ = self.sock.accept()
            self.accepted.set()
            raw.settimeout(self.total)
            if self.tls:
                ctx = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
                ctx.load_cert_chain(*cert())
                conn = ctx.wrap_socket(raw, server_side=True)
            else:
                conn = raw
            self._read_request(conn)
            if self.reply is not None:
                conn.sendall(self.reply)
                time.sleep(0.2)
                return
            self._watch(conn)
        except OSError:
            self.gone_at = time.monotonic()
        finally:
            with contextlib.suppress(OSError):
                if conn is not None:
                    conn.close()
            with contextlib.suppress(OSError):
                self.sock.close()
            self.finished.set()

    def gone_within(self, stop_at: float, limit: float = 1.0) -> Optional[float]:
        """Seconds from *stop_at* to the client's connection going, waiting at
        most *limit* + a little; None when it did not go in that time."""
        self.finished.wait(limit + 0.5)
        if self.gone_at is None:
            return None
        return self.gone_at - stop_at

    def still_open(self) -> bool:
        return self.got_request.is_set() and not self.finished.is_set()

    def close(self) -> None:
        with contextlib.suppress(OSError):
            self.sock.close()
