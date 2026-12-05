"""nightlyred (2026-10-09): Add a model's live list asks every saved key at
once -- and really at once.

The nightly red: tests/settings_redesign/test_api_keys.py::
test_a_model_picks_from_the_saved_keys_of_its_provider waited 60 s for the
model list and gave up. Measured cause: every discovery call built its own
``httpx.AsyncClient``, and each one built a fresh certificate store (plus one
per proxy read from the environment) -- synchronous work on the event loop,
so the "parallel" asks ran one after another: 34 saved keys behind a proxy
took 74 s. The fix shares one TLS context (server/engine_rebuild/capabilities/
shared_tls.py). These tests hold it:

  * the context is built once and checks certificates exactly as before;
  * no discovery client under capabilities/ builds its own (the enforcer
    for the lesson: a new adapter that forgets is caught here);
  * the live list over many saved keys, behind a proxy, builds NO new TLS
    context at all -- the measure, not a stopwatch.

Run: py -m pytest tests/test_nightlyred_shared_tls.py -v
"""
from __future__ import annotations

import asyncio
import os
import re
import socket
import ssl
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)

from server.engine_rebuild.capabilities import roster_listing  # noqa: E402
from server.engine_rebuild.capabilities.shared_tls import shared_tls  # noqa: E402

CAPABILITIES = os.path.join(REPO, "server", "engine_rebuild", "capabilities")


def test_one_context_checking_certificates_as_before():
    ctx = shared_tls()
    assert ctx is shared_tls()
    assert isinstance(ctx, ssl.SSLContext)
    assert ctx.verify_mode == ssl.CERT_REQUIRED and ctx.check_hostname is True
    assert ctx.cert_store_stats()["x509_ca"] > 0, "no trusted roots loaded"


def _client_calls(text):
    """Each ``AsyncClient(`` call with its argument text (balanced parens)."""
    out = []
    for m in re.finditer(r"AsyncClient\(", text):
        depth, i = 1, m.end()
        while depth and i < len(text):
            depth += {"(": 1, ")": -1}.get(text[i], 0)
            i += 1
        out.append((text.count("\n", 0, m.start()) + 1, text[m.end():i - 1]))
    return out


def test_every_discovery_client_shares_the_one_context():
    seen, bare = 0, []
    for root, _dirs, files in os.walk(CAPABILITIES):
        for name in files:
            if not name.endswith(".py"):
                continue
            path = os.path.join(root, name)
            with open(path, encoding="utf-8") as fh:
                text = fh.read()
            for line, args in _client_calls(text):
                seen += 1
                if "verify=shared_tls()" not in args:
                    bare.append("%s:%d" % (os.path.relpath(path, REPO), line))
    assert seen >= 10, "the scan found too few clients to be reading the right folder (%d)" % seen
    assert bare == [], "these discovery clients build their own TLS context: %s" % bare


def _closed_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def test_the_live_list_behind_a_proxy_builds_no_tls_context_per_key(monkeypatch):
    dead = "http://127.0.0.1:%d" % _closed_port()
    for var in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY"):
        monkeypatch.setenv(var, dead)
    for var in ("NO_PROXY", "no_proxy", "SSL_CERT_FILE", "SSL_CERT_DIR"):
        monkeypatch.delenv(var, raising=False)
    shared_tls()                                   # built before the count starts
    built = []
    real = ssl.create_default_context

    def counting(*a, **k):
        built.append(1)
        return real(*a, **k)
    monkeypatch.setattr(ssl, "create_default_context", counting)
    # saved keys with no address of their own go to the provider's https
    # address -- through the (closed) proxy, like a person behind one offline
    records = [{"id": "k%d" % i, "provider": "anthropic", "model": "", "base_url": "",
                "api_key": "sk-ant-api03-test-%04d" % i, "enabled": True} for i in range(8)]
    out = asyncio.run(roster_listing.list_live_models("anthropic", records))
    assert len(out["sources"]) == 8 and not out["live"], out["sources"]
    assert built == [], "%d TLS contexts were built for 8 keys" % len(built)
