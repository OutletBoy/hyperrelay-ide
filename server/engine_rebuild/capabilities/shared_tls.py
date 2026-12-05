"""One TLS context for every model-discovery call (nightlyred, 2026-10-09).

WHY: each new httpx AsyncClient builds a fresh certificate store when it is
made -- and one more for every proxy it reads from the environment
(HTTP_PROXY / HTTPS_PROXY / ALL_PROXY). That work is synchronous, so inside the
event loop it runs one client at a time: measured on this PC, about 0.5 s per
client with no proxy and about 2 s per client behind a proxy. Add a model's
live list asks every saved key of a provider at once (``asyncio.gather`` in
``roster_listing.list_live_models``), so with 34 saved keys behind a proxy the
list took 74 s instead of a few -- the cause of the nightly
``test_a_model_picks_from_the_saved_keys_of_its_provider`` red.

WHAT: the context httpx would build by default (``httpx.create_ssl_context()``:
certifi's roots, or SSL_CERT_FILE / SSL_CERT_DIR when set), built ONCE and
handed to every client as ``verify=``. Certificate checking is unchanged:
hostname check on, certificates required. An ``ssl.SSLContext`` is safe to
share between clients and threads.

Every httpx AsyncClient made under ``server/engine_rebuild/capabilities/``
passes ``verify=shared_tls()``; tests/test_nightlyred_shared_tls.py enforces it.
"""
from __future__ import annotations

import functools
import ssl

import httpx


@functools.lru_cache(maxsize=1)
def shared_tls() -> ssl.SSLContext:
    """The process's one client TLS context (built on first use)."""
    return httpx.create_ssl_context()
