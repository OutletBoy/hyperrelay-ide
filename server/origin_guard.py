"""Is this request from the IDE's own page, or from somebody else's?

>>> "LOOPBACK IS THE GATE" IS DEFEATED BY THE BROWSER, BECAUSE THE BROWSER IS
ON LOOPBACK. <<<

The local IDE asks for no credential, and it is right not to: a process on this
machine is the person using it. But a TAB is not a process. Any website the
person visits can run JavaScript that calls ``http://localhost:8080/api/...``,
and that request arrives on loopback like every other. The assumption that
being on loopback proves who you are holds for a program and does not hold for
a page.

Until 2026-09-16 the IDE answered those calls twice over:

1. every JSON reply carried ``Access-Control-Allow-Origin: *`` -- 53 sites
   across 13 files -- which is the server telling the browser *let that page
   read this*; and
2. ``do_OPTIONS`` answered 200 for EVERY path with ``Allow-Methods`` and
   ``Allow-Headers``, so a foreign page was not even confined to the shapes
   that need no preflight.

Dropping those headers stops a page READING the answer. **It does not stop the
request EXECUTING.** A cross-origin ``POST`` that qualifies as a CORS *simple
request* is sent with no preflight at all, and the server acts on it whether or
not the browser ever lets the page see the reply -- so a page could still press
a switch, or restart the server, blind. This module is the second half: the
request itself is refused.

WHAT IT READS, AND WHY THOSE TWO HEADERS
----------------------------------------
``Origin`` and ``Sec-Fetch-Site`` are *forbidden request headers*: page
JavaScript cannot set, strip or forge either one. The browser writes them, so
they say where the request really came from.

>>> A REQUEST WITH NO ``Origin`` AT ALL PASSES, AND THAT IS DELIBERATE. <<<
That is ``curl``, both launchers, the loop's own probes, the watchdog -- every
non-browser client on this machine. A browser puts ``Origin`` on every
cross-origin state-changing request it makes, so the omission is a statement
that this is not a tab. What this module does NOT claim to stop is a program
already running on this PC; that is a different problem with a different
answer, and pretending otherwise would be a false promise.

``Sec-Fetch-Site`` is a SECOND check, never a substitute: it catches the shapes
that carry no ``Origin`` -- an ``<img src>`` or ``<script src>`` aimed at this
IDE from another page. A client that omits it is not trusted any more for the
omission.

WHAT COUNTS AS "THIS SERVER"
----------------------------
Scheme, host and port -- compared the way a browser compares them, and every
one of the three answered by the KERNEL rather than by a header:

* the PORT is ``getsockname()[1]``: the port this connection actually arrived
  on;
* the HOST is ``getsockname()[0]``: the local address this connection actually
  arrived on, or any spelling of loopback (``localhost``, ``127.0.0.1``,
  ``[::1]``), which the person uses interchangeably and always reaches;
* the SCHEME is ``http``, because nothing in this repo wraps a socket in TLS.

On an exposed bind that admits the phone with no special case: the IDE answers
on a LAN address, the page the phone loads is served FROM that address, so the
phone's requests carry it as their ``Origin`` -- and the kernel reports that
same address for the phone's connection.

>>> WHY NOT THE ``Host`` HEADER: DNS REBINDING. (2026-09-16, and this cost a
second attempt at this file.) <<<
An earlier version of this guard accepted an origin whose host equalled the
host in the request's own ``Host`` header, reasoning that page JavaScript can
forge neither header so equal host means same origin. The reasoning about
forgery is true and the conclusion is still wrong, because the attacker never
forges anything. They serve their page from a name they own **on this
listener's port number**, then repoint that name at ``127.0.0.1``. The browser
now honestly sends ``Host: evil.example.com:8080`` and
``Origin: http://evil.example.com:8080`` -- the two agree by construction, the
comparison passes, and the browser treats the call as SAME-ORIGIN, so dropping
``Access-Control-Allow-Origin`` does not help either. Measured against a real
server, that shape wrote IDE state, turned PHONE MODE on, and ran
``claude --version`` as a subprocess.

The kernel cannot be rebound. It answered the connection on ``127.0.0.1``, and
no name is an address.

>>> THE PRICE, PAID KNOWINGLY: REACHING THE IDE BY A NAME IS REFUSED. <<<
An mDNS ``something.local``, a hosts-file entry or a router-assigned name all
resolve to this machine and are all refused, because there is no way to admit
a name IN GENERAL that does not also admit a REBOUND name -- to this server the
two requests are byte-identical. The wifi phone URL is untouched: it is an IPv4
literal built from the same ``getsockname()`` call
(``server/phoneaccess.py`` ``lan_ip()``).
``tests/test_originblind_cors.py``
``test_reaching_the_ide_by_a_NAME_is_refused_ON_PURPOSE`` is that decision
written down, so the next person to meet the refusal can tell it from a bug.

>>> AND ONE NAME IS ALLOWED, BECAUSE THE IDE ITSELF PRINTS IT. <<<
Phone mode's *from anywhere* bookmark is built NAME-FIRST from this machine's
own Tailscale identity (``server/phonemode.py`` ``urls()`` ->
``tailscale.get("name") or tailscale.get("address")``). Measured on the
author's machine, that URL is ``http://rain-extractor.tailnet-redacted.ts.net:<port>/?k=...``
-- a name -- so a rule that refused every name would 403 every call the page
behind the IDE's own printed bookmark makes. That is not a trade anybody
priced; it is a shipped affordance broken.

The entry is therefore narrow on purpose, and it is DERIVED, never a pattern:

* the name must be exactly the one this machine's own Tailscale reports, and
* the connection must have ARRIVED on the Tailscale address that reports it.

An attacker cannot serve a page from a name inside somebody else's tailnet, so
this admits nobody a rebind could reach; and because the name only counts on
the tailnet interface, the rebinding shape -- which arrives on ``127.0.0.1`` --
never consults the list at all. Anything else with a name still gets the
refusal above.

A Tailscale read that FAILS (a busy PC misses the command line's budget) keeps
the name that was last vouched for and is asked again within seconds; only a
read that answered can take the name away (``_identity_from``).

EVERY REFUSAL WRITES ONE LINE on the server's console -- the path, the kind of
origin (loopback, lan, tailnet, name, other, null, none) and why -- and never
the host, the address or the key (``log_refusal``).

Everything here fails CLOSED: a shape that will not parse is not this server.
"""

import ipaddress
from urllib.parse import urlparse, urlsplit

#: The one hostname that means "this machine" without being an IP address.
#: Every other spelling is decided by ``ipaddress``, so no list of them has to
#: be kept correct.
LOOPBACK_NAMES = ("localhost",)

#: What this listener speaks. Nothing in this repo wraps a socket in TLS, so an
#: ``https://`` origin on the same host and port is a DIFFERENT origin by the
#: same rule the browser uses, and is refused.
OWN_SCHEME = "http"

#: The values of ``Sec-Fetch-Site`` that are not somebody else's page:
#: ``same-origin`` is this IDE, ``none`` is a person typing the address or
#: opening a bookmark. Anything else -- ``cross-site``, ``same-site`` -- is a
#: page that is not this one, and ``same-site`` matters because two ports on
#: 127.0.0.1 are the same SITE and different ORIGINS.
OWN_FETCH_SITES = ("same-origin", "none")

#: Everything the guard covers on a GET. The document is deliberately outside
#: it: opening the IDE from a link, a bookmark or the phone's QR code is a
#: NAVIGATION, which carries no ``Origin`` and must keep working.
API_PREFIX = "/api/"

#: How long a derived name is trusted before this machine is asked again.
#: Asking costs a subprocess (``tailscale status --json``), and the answer
#: changes when the person signs out of Tailscale and back in -- rare. Without
#: a cache, a foreign page aiming at the tailnet address could make the IDE
#: spawn a process per request, which is a worse defect than the one this
#: closes.
NAME_CACHE_SECONDS = 60.0

#: How soon a Tailscale read that FAILED is asked again. Short, because until
#: it answers a phone that has never been vouched for cannot use the name
#: bookmark; still a wait, so a foreign page cannot make the IDE spawn a
#: process per request.
FAILED_READ_RETRY_SECONDS = 5.0

#: Said to a page, so it says nothing a page did not already know.
NOT_FROM_THIS_PAGE = (
    "This request did not come from the HyperRelay page, so it was not carried out."
)


def strip_scope(host):
    """``[fe80::1%12]`` -> ``fe80::1``. Brackets, case and zone index removed.

    >>> THE ZONE INDEX IS THE TRAP. <<< On an IPv6 link-local address
    ``getsockname()`` returns a ZONE INDEX -- the ``%12`` that tells this
    kernel which interface it means. A browser's ``Origin`` never carries one,
    because the zone means nothing anywhere but here. Comparing the two
    unstripped would refuse the human on their own link-local address.
    """
    host = (host or "").strip().strip("[]").lower()
    return host.split("%", 1)[0]


def is_loopback_host(host):
    """True for every spelling of "this machine" a browser can put in a URL."""
    host = strip_scope(host)
    if host in LOOPBACK_NAMES:
        return True
    try:
        return bool(ipaddress.ip_address(host).is_loopback)
    except ValueError:
        return False


def same_address(left, right):
    """Two spellings of one ADDRESS, compared as addresses where they are ones.

    ``::1`` and ``0:0:0:0:0:0:0:1`` are one address written two ways, and
    ``ipaddress`` settles it. Anything that will not parse as an address falls
    back to an exact string match -- so a NAME never compares equal to the
    address the kernel reports, which is the refusal this guard is built on.
    """
    if not left or not right:
        return False
    try:
        return ipaddress.ip_address(left) == ipaddress.ip_address(right)
    except ValueError:
        return left == right


def local_port(handler):
    """The port this request actually ARRIVED on, asked of the kernel.

    Not the ``Host`` header: that is the caller's claim about where it thinks
    it is, and a guard built on the caller's own claim is not a guard. Returns
    ``None`` when neither the connection nor the server will say, and a
    ``None`` port matches no origin, so an unusual shape refuses.
    """
    try:
        return handler.connection.getsockname()[1]
    except Exception:
        pass
    address = getattr(getattr(handler, "server", None), "server_address", None) or ()
    return address[1] if len(address) > 1 else None


def local_address(handler):
    """The address on THIS machine that the request actually arrived on.

    ``getsockname()`` is the local end of the accepted connection, reported by
    the kernel. It is the one fact in the exchange the caller has no say in:
    ``Host`` is where the browser AIMED, and after a DNS rebind the browser is
    honestly aimed at a name the attacker owns.

    Returns ``None`` when the socket will not say, and a ``None`` address
    matches no origin -- so an unusual shape refuses rather than admits.
    There is deliberately NO fallback to ``server.server_address[0]``: on an
    exposed bind that is the wildcard ``0.0.0.0``, which is not an address any
    caller can have come from and must never be compared against one.
    """
    try:
        name = handler.connection.getsockname()
    except Exception:
        return None
    if not name:
        return None
    return strip_scope(name[0]) or None


#: ``{"at": monotonic, "names": frozenset, "addresses": frozenset, "failed": bool}``.
#: Two threads may both refresh it; both write the same answer, so the race is
#: harmless and is not worth a lock on a request path.
_derived_names = {"at": 0.0, "names": frozenset(), "addresses": frozenset(), "failed": False}


def _detect_tailscale():
    """This machine's own Tailscale identity, or the absent shape.

    A function rather than a top-level import so that ``origin_guard`` stays
    importable on its own, the subprocess is never touched at import time, and
    a test can replace this one name.
    """
    from server.phonemode_tailscale import detect_tailscale
    return detect_tailscale()


def reset_name_cache():
    """Forget the derived names. For tests, and for a caller that knows the
    machine's identity has just changed."""
    _derived_names.update({"at": 0.0, "names": frozenset(), "addresses": frozenset(),
                           "failed": False})


def _identity_from(info):
    """``(names, addresses)`` for a read that SAID something, else ``None``.

    >>> A READ THAT FAILED IS NOT A READ THAT SAID "NO NAME". <<< (phoneparity
    D0, 2026-09-23.) ``detect_tailscale`` asks the command line twice with a
    4 s budget each, and a busy or just-woken PC misses it: the answer then
    carries the address and no name. Storing that as "this PC has no name"
    refused every write from the name bookmark for the whole cache window,
    with this module's own sentence -- the LA's "save failed" on the phone.
    So only three answers are findings: signed in with a name, signed out
    (the command line answered with no address), and signed in with no name
    on the self node (the status document parsed and carried none). Anything
    else -- a status that timed out, a silent command line answered by the
    interface sweep, nothing at all -- is ``None``: keep what was vouched.
    """
    if not isinstance(info, dict):
        return None
    from_cli = info.get("source") == "cli"
    if info.get("ready"):
        name = (info.get("name") or "").strip().rstrip(".").lower()
        address = strip_scope(info.get("address") or "")
        if name and address:
            return frozenset([name]), frozenset([address])
        if from_cli and info.get("name_source") == "absent":
            return frozenset(), frozenset()
        return None
    if from_cli:
        return frozenset(), frozenset()             # answered: signed out
    return None


def derived_identity():
    """``(names, addresses)`` this machine answers to beyond its own sockets.

    Today that is exactly the Tailscale identity, because that is the only
    NAME the IDE ever prints for itself. Fails CLOSED on a machine that never
    vouched for a name. A read that FAILS keeps the last identity that was
    vouched for (it only ever counts on the interface that vouched for it) and
    is asked again after ``FAILED_READ_RETRY_SECONDS`` rather than the full
    cache window -- see ``_identity_from``.
    """
    import time

    now = time.monotonic()
    wait = FAILED_READ_RETRY_SECONDS if _derived_names.get("failed") else NAME_CACHE_SECONDS
    if _derived_names["at"] and (now - _derived_names["at"]) < wait:
        return _derived_names["names"], _derived_names["addresses"]
    try:
        found = _identity_from(_detect_tailscale())
    except Exception:
        found = None                            # absent, unreachable, anything
    if found is None:
        _derived_names.update({"at": now, "failed": True})
    else:
        _derived_names.update({"at": now, "names": found[0], "addresses": found[1],
                               "failed": False})
    return _derived_names["names"], _derived_names["addresses"]


def names_answered_on(local):
    """The names this listener also answers to ON THIS LOCAL ADDRESS.

    >>> THE ADDRESS CLAUSE IS WHAT KEEPS THIS SAFE. <<< The name counts only
    on the interface whose owner vouched for it, so the DNS-rebinding shape --
    which arrives on ``127.0.0.1`` -- never reaches this list at all.
    """
    if not local or is_loopback_host(local):
        # Loopback is already decided above, and the IDE never prints a NAME
        # for it. Returning here keeps the rebinding shape -- and every other
        # foreign request to the local IDE -- off the subprocess path entirely.
        return frozenset()
    names, addresses = derived_identity()
    if not names:
        return frozenset()
    if not any(same_address(local, address) for address in addresses):
        return frozenset()
    return names


def is_api_request(handler):
    """Does this request target the API -- asked the way the DISPATCHER asks?

    >>> THE GUARD AND THE GUARDED THING MUST TEST THE SAME STRING. <<<
    ``server/routes/__init__.py`` routes on ``urlparse(handler.path).path``.
    Testing ``handler.path`` RAW tested a different string: RFC 7230 section
    5.3.2 allows an ABSOLUTE-FORM request target
    (``GET http://host/api/config HTTP/1.1``) and ``BaseHTTPRequestHandler``
    hands it to the handler unchanged, so the raw target did not begin with
    ``/api/`` while the parsed path did. Guard skipped; route served
    (2026-09-16, CQ finding F2).

    Fails CLOSED: a target that will not parse is treated as the API, because
    refusing an odd shape costs nothing and admitting one costs the gate.
    """
    raw = getattr(handler, "path", "") or ""
    try:
        path = urlparse(raw).path or ""
    except ValueError:
        return True
    return path.startswith(API_PREFIX)


#: Why a request was refused, in the words the refusal log line uses. They
#: say what KIND of thing was wrong and never the host, the address or the
#: key: the log is read by a person, and copied into chats.
WHY_UNREADABLE = "the origin does not parse"
WHY_NULL = "origin null -- a sandboxed frame or a local file, not this page"
WHY_HTTPS = "https -- this IDE serves http only, so an https page is another server's"
WHY_SCHEME = "not a web page address"
WHY_NO_HOST = "the origin names no host"
WHY_PORT = "another port -- another program's page"
WHY_ADDRESS = "another address than the one this connection arrived on"
WHY_NAME_NOT_OURS = "a name that is not this PC's Tailscale name"
WHY_NAME_OFF_TAILSCALE = "this PC's Tailscale name, but not over Tailscale"
WHY_NAME_UNVOUCHED = "a name, and Tailscale has not told this PC its name yet"
WHY_FETCH_SITE = "Sec-Fetch-Site: %s -- the browser says another site's page"

#: 100.64.0.0/10 is where Tailscale gives out addresses (also shared carrier
#: space, so this only LABELS a log line and never admits anything).
_TAILNET = ipaddress.ip_network("100.64.0.0/10")
_TAILNET_V6 = ipaddress.ip_network("fd7a:115c:a1e0::/48")


def origin_kind(host):
    """``loopback`` / ``lan`` / ``tailnet`` / ``name`` / ``other`` for a log
    line: the KIND of host an origin carried, never the host."""
    host = strip_scope(host)
    if not host:
        return "none"
    if is_loopback_host(host):
        return "loopback"
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return "name"
    if address in (_TAILNET if address.version == 4 else _TAILNET_V6):
        return "tailnet"
    if address.is_private or address.is_link_local:
        return "lan"
    return "other"


def origin_verdict(origin, handler):
    """``(True, kind, "")`` when ``origin`` is this listener's own origin, else
    ``(False, kind, why)``. Fails closed: an origin that will not parse is not
    this server."""
    if origin.strip().lower() == "null":
        return False, "null", WHY_NULL
    try:
        parts = urlsplit(origin)
        port = parts.port
    except ValueError:                      # a port that is not a number
        return False, "unreadable", WHY_UNREADABLE
    hostname = strip_scope(parts.hostname or "")
    kind = origin_kind(hostname)
    if parts.scheme != OWN_SCHEME:
        # Not admitted even for this PC's own Tailscale name: an https page
        # reaches this IDE only through ``tailscale serve``, which delivers it
        # to the LOOPBACK door -- the one with no phone key. That is a door
        # decision, not an origin one (phoneparity handback, D1).
        return False, kind, WHY_HTTPS if parts.scheme == "https" else WHY_SCHEME
    if not hostname:
        return False, kind, WHY_NO_HOST
    if port is None:
        port = 80                           # what the browser means by omitting it
    if port != local_port(handler):
        return False, kind, WHY_PORT
    if is_loopback_host(hostname):
        return True, kind, ""
    # The exposed bind: the phone's page came from the LAN address the KERNEL
    # says this connection arrived on. Never the ``Host`` header -- a rebound
    # name matches that and does not match this.
    local = local_address(handler)
    if same_address(hostname, local):
        return True, kind, ""
    if kind != "name":
        return False, kind, WHY_ADDRESS
    # The one name the IDE prints for itself, and only on the interface that
    # vouched for it. See the module docstring. ``name.`` is the same DNS name
    # written fully qualified, and is compared as that name.
    name = hostname.rstrip(".")
    if name in names_answered_on(local):
        return True, kind, ""
    return False, kind, _why_name_refused(name, local)


def _why_name_refused(name, local):
    """Which of the three name refusals this is -- read off the CACHE for a
    loopback arrival, so the rebinding shape still never spawns a process."""
    if not local or is_loopback_host(local):
        known = _derived_names["names"]
        return WHY_NAME_OFF_TAILSCALE if name in known else WHY_NAME_NOT_OURS
    names, addresses = derived_identity()
    if name in names:
        return WHY_NAME_OFF_TAILSCALE
    if not names and any(same_address(local, address) for address in addresses):
        return WHY_NAME_UNVOUCHED
    return WHY_NAME_NOT_OURS


def origin_is_this_server(origin, handler):
    """True only when ``origin`` is this listener's own origin.

    Fails closed: an origin this cannot parse is not this server.
    """
    return origin_verdict(origin, handler)[0]


def refusal_reason(handler):
    """``None`` for a request that may run, else ``(kind, why)``.

    PRESENT-AND-WRONG is what is refused. A request with NO ``Origin`` at all
    is not a browser, and those keep working exactly as before. ``Origin:
    null``, which is what a sandboxed frame or a ``data:`` URL sends, is
    present and is not this server, so it is refused.
    """
    headers = getattr(handler, "headers", None)
    if headers is None:
        return None
    origin = (headers.get("Origin") or "").strip()
    kind = "none"
    if origin:
        admitted, kind, why = origin_verdict(origin, handler)
        if not admitted:
            return kind, why
    site = (headers.get("Sec-Fetch-Site") or "").strip().lower()
    if site and site not in OWN_FETCH_SITES:
        return kind, WHY_FETCH_SITE % site
    return None


def request_is_from_another_page(handler):
    """True when a browser said this request came from somewhere that is not
    this IDE. See ``refusal_reason``."""
    return refusal_reason(handler) is not None


def log_refusal(handler, kind, why):
    """ONE line on the server's console for each refusal (phoneparity D1).

    Until 2026-09-23 a refusal left no trace, so the LA's refused save could
    not be traced to the address the phone used. The line names the method,
    the PATH (never the query: a phone's first request carries the key in
    it), the kind of origin and why -- never the name, the address or the key.
    """
    try:
        path = urlparse(getattr(handler, "path", "") or "").path or "?"
    except ValueError:
        path = "?"
    method = str(getattr(handler, "command", "") or "")
    print("[origin-guard] refused %s %s: kind=%s -- %s"
          % (method, path[:200], kind, why), flush=True)


def refuse_another_page(handler):
    """Answer 403 and write NO CORS header of any kind.

    The absence is the point: the refusal must not become the one reply a
    foreign page is allowed to read. Always returns ``True`` so a caller can
    write ``if guard(...): return``.

    >>> AND IT CLOSES THE CONNECTION. <<< The refusal is sent before the body
    is read; on a kept-alive connection that unread body would be parsed as
    the NEXT request -- one with no ``Origin``, which this guard admits
    (httpgate, server/httpgate.py).
    """
    import json

    payload = json.dumps({"ok": False, "error": NOT_FROM_THIS_PAGE}).encode("utf-8")
    handler.close_connection = True
    try:
        handler.send_response(403)
        handler.send_header("Content-Type", "application/json")
        handler.send_header("Content-Length", str(len(payload)))
        handler.send_header("Connection", "close")
        handler.end_headers()
        handler.wfile.write(payload)
    except Exception:
        # A caller that has already started a response, or a socket that has
        # gone away. The request is refused either way; nothing is carried out.
        pass
    return True


def guard(handler):
    """The one call a dispatcher makes. ``True`` means it has been refused."""
    refused = refusal_reason(handler)
    if refused is None:
        return False
    log_refusal(handler, *refused)
    return refuse_another_page(handler)
