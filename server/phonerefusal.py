"""phonerefusal -- the page a phone gets when the phone gate refuses it.

Before tsguide-2 a refused phone got a bare 403 and nothing else: a phone whose
saved sign-in had been cleared by Reset key, or a bookmark saved without the
key, showed an error page with no way forward. This is the replacement: still a
403, and a small plain page saying, in words, what to do (plan D6, ruled text).

WHAT IT MAY NOT CARRY
---------------------
No key, no address, no cookie and nothing of the IDE. The page is a constant:
nothing from the request -- path, query, Host, headers -- is ever written into
it, so it cannot reflect a credential the caller sent, and it names no address
a stranger could use. ``tests/test_phonesession.py`` shape-scans every byte of
it for anything key-shaped or address-shaped, with a planted positive control.

It carries no colours of its own: ``color-scheme`` hands the page to the
phone's light or dark theme, so no hardcoded palette drifts from the IDE's.
"""

from __future__ import annotations

import html

#: Ruled (plan D6). Plain words; the reader has never heard of a gate.
REFUSAL_SENTENCE = (
    "This phone needs to sign in again. On your PC, open Phone mode (the phone "
    "icon in the top bar) and scan the code, or open Settings > Integrations > "
    "Tailscale."
)

_HEADING, _, _REST = REFUSAL_SENTENCE.partition(". ")

_PAGE = (
    "<!doctype html>\n"
    "<html lang=\"en\"><head><meta charset=\"utf-8\">\n"
    "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">\n"
    "<meta name=\"referrer\" content=\"no-referrer\">\n"
    "<title>HyperRelay</title>\n"
    "<style>:root{color-scheme:light dark}"
    "body{margin:0;padding:24px;font:16px/1.5 system-ui,sans-serif}"
    "main{max-width:32rem;margin:0 auto}"
    "h1{font-size:20px;margin:0 0 12px}</style>\n"
    "</head><body><main>\n"
    "<h1>%s.</h1>\n"
    "<p>%s</p>\n"
    "</main></body></html>\n"
) % (html.escape(_HEADING), html.escape(_REST))

#: The whole body, as bytes. A constant: nothing about the request reaches it.
REFUSAL_PAGE = _PAGE.encode("utf-8")


def send_refusal(handler):
    """Answer ``handler``'s request with the 403 and this page.

    ``handler.end_headers`` still adds the gate's referrer policy. Logged the way
    ``send_error`` logged it. A HEAD gets the headers and no body.
    """
    handler.log_error("code %d, message %s", 403, "Forbidden")
    handler.send_response(403, "Forbidden")
    handler.send_header("Content-Type", "text/html; charset=utf-8")
    handler.send_header("Content-Length", str(len(REFUSAL_PAGE)))
    handler.send_header("Connection", "close")
    handler.end_headers()
    if handler.command != "HEAD":
        handler.wfile.write(REFUSAL_PAGE)
