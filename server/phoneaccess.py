"""phoneaccess -- which interfaces the HyperRelay IDE binds, and the key the
exposed launcher asks for.

Two launchers, one decision, made at the double-click:

* ``restart_server.bat`` starts the IDE on 127.0.0.1. Nothing on the wifi can
  reach it, and no key is asked for, because loopback IS the gate there.
* ``Start_IDE_For_Phone_EXPOSED.bat`` passes ``--host 0.0.0.0``. The IDE is then
  reachable from every device on the same wifi, so the gate in this module arms
  and every request -- the first page load included -- must carry the key that
  the launcher window printed.

**The default with no argument is loopback.** Before this module existed,
``server.py`` bound ``("", PORT)``, which is every interface, with no gate of any
kind on the surface that drives the LA's provider keys, a tool executor and their
file tree. That default is the hole this module closes.

WHAT THE KEY IS, STATED PLAINLY SO NOTHING DOWNSTREAM OVERSTATES IT
-------------------------------------------------------------------
The key is a house secret the LA hands to their own phone. It travels in the URL
they type, so it lands in that phone's browser history, and -- since slice
``phonemode-bookmark``, 2026-09-16 -- it SURVIVES a restart (``server/phonekey.py``)
and is changed only by pressing **Reset key** in the IDE. That is the whole point:
a key that rotated on every restart killed the phone's bookmark silently. The
copy in the phone's browser history therefore stays live until a reset, which is
why the banner says so in those words rather than the old ones. It does NOT ride
out in a ``Referer``: every response carries
``Referrer-Policy: no-referrer``, which is the half of the browser's copy a
server can close. It stops a device on the same wifi that was never given it.
It is not a login, it is not a password system, and it carries no cryptographic
guarantee about the traffic -- the LAN hop is plain HTTP either way. No banner,
comment or docstring in this slice claims otherwise.

**The one rule this module exists to keep: the key is NEVER in the served
bytes.** The page token that lives elsewhere in this repo is embedded in the page
it protects, and its own threat model admits that a caller who can ``GET`` the
page reads the token straight out of the bytes it is served. A secret that ships
inside the thing it protects protects nothing. So a caller that has not already
presented the key is handed a 403 and a constant page (``phonerefusal``), and a
caller that HAS presented it a cookie whose value is a SEPARATE string -- a
one-way keyed hash of the key (``phonepresence``), never the key. The key
therefore appears in no response THE GATE REACHES: not in a body, a header or a
redirect. Every route, every 404, every redirect and every refusal is downstream
of the strip, so for all of them that is structural rather than a habit.

**The one path it does NOT cover, named here so the sentence above is not read
as an absolute.** The gate and ``_phoneaccess_strip_credential`` both run behind
``super().parse_request()``. When the BASE parser rejects the request LINE itself
-- a line that is not two or three words -- CPython answers it there and then,
before this module resumes, and reflects that raw line into the status line and
into the body (a one-word line takes the HTTP/0.9 branch, which writes no headers
at all, so that response carries no ``Referrer-Policy`` either). A key sent on
such a line comes back to the caller that just sent it: a REFLECTION to the
holder, not a disclosure to anyone who does not already hold the key, and no
browser emits either shape. It is left that way deliberately -- stripping ahead
of the base parser means re-parsing every malformed byte the socket accepts,
before anything has validated it, to find a credential that by then has already
been handed back to its owner.

``tests/test_phoneaccess_bind.py`` measures every one of those claims against
real sockets on real ports, both polarities -- the reflection above included, by
``test_a_malformed_request_line_reflects_the_key_but_the_gated_path_never_does``,
which asserts it in BOTH directions so that closing it cannot happen quietly.
"""

from __future__ import annotations

import hmac
import ipaddress
import secrets
import socket
import textwrap
import threading
import urllib.parse

from server import httpgate, phonepresence as presence
from server.phonerefusal import send_refusal

# ---------------------------------------------------------------- the knob

DEFAULT_BIND_HOST = "127.0.0.1"
HOST_FLAG = "--host"

#: The port the IDE binds when nobody asks for another one. THE ONE PLACE this
#: number is written: ``server.py`` reads it from here through
#: ``resolve_bind_port`` rather than keeping a constant of its own, which is how
#: the file came to carry TWO ``PORT = 8080`` assignments and a comment
#: explaining which of them won.
DEFAULT_BIND_PORT = 8080
PORT_FLAG = "--port"

#: ``--port 0`` is not an address: it asks the OS for any free port. Whoever
#: binds it reads the real number back off the socket -- see ``main()`` in
#: server.py, which prints the banner only once it knows what it got.
EPHEMERAL_PORT = 0

#: Hosts that mean "every interface". An empty host is one of them -- that is
#: precisely what ``ThreadingHTTPServer(("", PORT), ...)`` was doing.
#:
#: ADR-072 -- this set is NOT the enforcer and does not have to be complete.
#: ``is_loopback_host`` fails closed: a spelling missing from here is not
#: recognised as loopback either, so it still ARMS the gate. The set only
#: decides which host ``browser_host`` substitutes for a URL. The enforcer is
#: the fail-closed default, pinned by
#: ``test_an_unrecognised_host_arms_the_gate_rather_than_disarming_it``.
WILDCARD_HOSTS = frozenset({"", "0.0.0.0", "::", "*"})

# --------------------------------------------------------------- the gate

TOKEN_QUERY_KEY = "k"
TOKEN_HEADER = "X-HyperRelay-Token"
SESSION_COOKIE_NAME = "hr_phoneaccess"
TOKEN_BYTES = 24
REMINDER_INTERVAL_SEC = 300.0

#: Written on EVERY response this mixin sees, armed or not.
#:
#: ``strip_token`` takes the key off the REQUEST, which closes everything the
#: SERVER can see. It cannot reach the BROWSER's copy: the URL the LA typed
#: stays in the address bar and in history, and a page served from that URL
#: puts the whole URL -- key included -- in the ``Referer`` of any cross-origin
#: request it makes. ``no-referrer`` is the only thing that stops that, and it
#: is unconditional because the leak does not depend on the gate: a phone
#: bookmark carrying ``?k=`` reused against a LOCAL start still holds the key
#: in the address bar, and the disarmed path would otherwise be the one way out.
REFERRER_POLICY_HEADER = "Referrer-Policy"
REFERRER_POLICY = "no-referrer"

#: The consequence, in the LA's own terms. Kept as one constant so the banner,
#: the repeating reminder and the launcher can never drift apart.
CONSEQUENCE = "Anyone on your wifi can use your IDE, your keys and your files."
REACH = "Your wifi -- and, if Tailscale is running on this PC, your own phone from anywhere. Never the open internet."

#: The ruled clause that replaced "and it changes every time this window is
#: restarted" when the key started surviving restarts (slice phonemode-bookmark,
#: 2026-09-16). Kept as its own constant because it has to appear in TWO places
#: -- this module's banner and ``Start_IDE_For_Phone_EXPOSED.bat``, which prints
#: its own copy before python starts -- and a batch file cannot import anything.
#: ``test_the_launcher_and_the_banner_say_the_same_thing_about_the_keys_life``
#: pins them to each other in both polarities, so neither can be edited alone.
#: The button is "Make a new key" since phonelink (D7, 2026-09-22).
KEY_RESET_CLAUSE = "it stays the same until you press Make a new key in the IDE"

#: The claim that became FALSE the day the key started surviving restarts. It is
#: kept, named, so the pin above can assert its ABSENCE from both copies: a
#: sentence that has quietly become untrue is worse than no sentence, because
#: the reader has learned to trust it (the same reasoning that banned the
#: mobile-data denial).
KEY_ROTATES_ON_RESTART_CLAIM = "changes every time"

#: What the banner says the key IS, and how long it lasts. Ruled: where it
#: breaks across the 68-column frame is display, what it says is the ruling.
#:
#: >>> THE HISTORY SENTENCE WAS RE-READ RATHER THAN CARRIED OVER. It used to be
#: true and harmless: the key landed in the phone's browser history and then
#: went stale at the next restart, so the copy in history stopped opening
#: anything on its own. It does not go stale any more. The sentence therefore
#: had to change with the behaviour -- it now says the history copy STAYS and
#: KEEPS WORKING -- rather than being left standing as a half-truth or dropped
#: to make the paragraph shorter. <<<
KEY_LIFETIME = (
    "That key is a house secret. It keeps out a device on your wifi that was "
    "never given it, and it does nothing beyond that. You type it into a URL, "
    "so it lands in your phone's browser history -- and it stays there and "
    "keeps working, because " + KEY_RESET_CLAUSE + "."
)


#: The banner draws its own frame at ``"=" * BANNER_WIDTH`` and the LA reads it
#: in an 80-column cp1252 console. Anything wider breaks across the frame, and
#: the sentence that breaks is the warning.
BANNER_WIDTH = 68

#: The line above the printed URL. Ruled (ADR-111). The URL is built from
#: ``lan_ip()`` and stays that way, so this sentence carries the whole of what
#: changed when Tailscale arrived: the address printed is the wifi one, and from
#: anywhere else the LA swaps it for this PC's Tailscale name.
PHONE_URL_LABEL = (
    "On your phone, open (on wifi as printed; from anywhere, swap the address "
    "for this PC's Tailscale name):"
)

#: The auto-open line ``server.py`` prints when it opens the PC's OWN tab. It
#: lives here, beside the URL it prints, because of the copy trap below: the
#: line and the correction under it are one thing and must not be able to drift
#: apart across two modules.
BROWSER_OPEN_PREFIX = "[Browser] Opening "

#: Printed directly UNDER the auto-open line on an exposed start, and the whole
#: point of it. The address on that line is loopback, so it is the one address
#: on screen that cannot work from a phone.
BROWSER_URL_IS_THIS_PC = (
    "The address above is this PC's own browser. It will not work from "
    "your phone."
)


def wrap_to_width(text, indent="", width=BANNER_WIDTH):
    """Break ``text`` across lines no wider than ``width``, WITHOUT editing it.

    ``REACH``, ``CONSEQUENCE`` and ``PHONE_URL_LABEL`` are ruled strings
    (ADR-111). This function decides where they BREAK and never what they SAY,
    which is why both ``break_long_words`` and ``break_on_hyphens`` are off:
    either would put a line end INSIDE a word, so the wrap could no longer be
    undone by joining the lines with single spaces. That round trip is the
    property ``test_wrapping_never_eats_duplicates_or_reorders_a_single_word``
    asserts, and it is what makes a wrapper -- a silent-failure surface -- safe
    to put in front of a sentence somebody ruled.

    ``indent`` is subtracted from ``width``, so the caller states the indent the
    line actually carries and the frame still holds. A token longer than the
    remaining width comes back whole on its own line rather than cut in half: a
    URL broken across two lines cannot be typed into a phone.
    """
    lines = textwrap.wrap(
        text,
        width=max(width - len(indent), 1),
        initial_indent=indent,
        subsequent_indent=indent,
        break_long_words=False,
        break_on_hyphens=False,
    )
    return lines or [indent + text]


def resolve_bind_host(argv=None):
    """The host to bind, read from the command line and from nowhere else.

    The command line is deliberately the ONLY knob. An environment variable
    would be inherited by every subprocess the IDE's tool executor spawns, and
    -- worse -- one left behind in a shell profile would silently expose a
    launch the LA believed was local. What started the process decides.

    ``argv`` is the argument list WITHOUT the program name (``sys.argv[1:]``).
    """
    args = [str(a) for a in (argv or [])]
    prefix = HOST_FLAG + "="
    for index, arg in enumerate(args):
        if arg == HOST_FLAG and index + 1 < len(args):
            return args[index + 1].strip()
        if arg.startswith(prefix):
            return arg[len(prefix):].strip()
    return DEFAULT_BIND_HOST


def resolve_bind_port(argv=None, default=DEFAULT_BIND_PORT):
    """The port to bind, read from the command line and from nowhere else.

    The same one knob, for the same reason, as ``resolve_bind_host``: what
    started the process decides, and no environment variable can move the IDE
    to another port behind the person who launched it.

    Both spellings are accepted -- ``--port 8081`` and ``--port=8081`` -- and
    the FIRST one wins, exactly as the host flag does.

    ``0`` is allowed and means "any free port, chosen by the OS". It is a
    request rather than an address, so the caller must read the real port back
    off the bound socket before printing it at anybody.

    A port that is not a number, or not a port, STOPS the server with a line a
    person can act on. Starting on some other port than the one asked for would
    be worse than not starting: the browser would open on an address nothing is
    listening to.

    ``argv`` is the argument list WITHOUT the program name (``sys.argv[1:]``).
    """
    args = [str(a) for a in (argv or [])]
    prefix = PORT_FLAG + "="
    raw = None
    for index, arg in enumerate(args):
        if arg == PORT_FLAG and index + 1 < len(args):
            raw = args[index + 1].strip()
            break
        if arg.startswith(prefix):
            raw = arg[len(prefix):].strip()
            break
    if raw is None:
        return int(default)
    try:
        port = int(raw, 10)
    except ValueError:
        raise SystemExit(
            "HyperRelay cannot start: %s %s is not a number. Use a port between "
            "1 and 65535, or %s 0 to let this PC pick a free one."
            % (PORT_FLAG, raw or "(nothing)", PORT_FLAG)
        )
    if not 0 <= port <= 65535:
        raise SystemExit(
            "HyperRelay cannot start: %s %d is not a port. Use a port between 1 "
            "and 65535, or %s 0 to let this PC pick a free one."
            % (PORT_FLAG, port, PORT_FLAG)
        )
    return port


def is_loopback_host(host):
    """True only when a socket bound to ``host`` is unreachable from the wifi.

    Anything this function cannot positively identify as loopback is treated as
    exposed, so an unresolvable or unusual host ARMS the gate rather than
    disarming it.
    """
    text = (host or "").strip().lower()
    if text in WILDCARD_HOSTS:
        return False
    if text == "localhost":
        return True
    try:
        return bool(ipaddress.ip_address(text.strip("[]")).is_loopback)
    except ValueError:
        return False


def is_exposed_host(host):
    """True when a socket bound to ``host`` can be reached from the local network."""
    return not is_loopback_host(host)


def browser_host(bind_host):
    """The host to put in a URL that must actually connect to ``bind_host``.

    A wildcard bind is not a destination, so it becomes 127.0.0.1. ``localhost``
    becomes 127.0.0.1 too: measured on this machine, ``getaddrinfo("localhost")``
    returns ``::1`` first, and a server bound to 127.0.0.1 refuses that address
    before the client falls back. IPv6 literals are bracketed for the URL.
    """
    host = (bind_host or "").strip()
    lowered = host.lower()
    if lowered in WILDCARD_HOSTS or lowered == "localhost":
        return "127.0.0.1"
    bare = host.strip("[]")
    try:
        address = ipaddress.ip_address(bare)
    except ValueError:
        return host
    return "[%s]" % bare if address.version == 6 else bare


def lan_ip():
    """This machine's address on the wifi, or None.

    A UDP socket is "connected" toward a documentation address; no packet is
    sent and no privilege is needed. The kernel picks the outbound interface and
    ``getsockname`` reports it.
    """
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect(("203.0.113.1", 9))   # TEST-NET-3, RFC 5737
        return sock.getsockname()[0]
    except OSError:
        return None
    finally:
        sock.close()


def _print_now(line):
    """The default reminder printer. Flushes, because a warning that sits in
    a block buffer when stdout is redirected is a warning nobody reads."""
    print(line, flush=True)


def _matches(presented, expected):
    """Constant-time equality for a presented credential.

    Both sides go to bytes first: ``hmac.compare_digest`` refuses str arguments
    that are not ASCII-only, and a request can carry anything at all.
    """
    if not presented or not expected:
        return False
    try:
        return hmac.compare_digest(
            str(presented).encode("utf-8", "replace"),
            str(expected).encode("utf-8", "replace"),
        )
    except (TypeError, ValueError):
        return False


def strip_token(path):
    """Return ``path`` with the key parameter removed, byte-for-byte otherwise.

    The credential stops at the gate. Anything downstream -- a route, a 404 body,
    an access-log line, a ``Referer`` the page later sends -- must never see it.
    Two failures fall out of leaving it on the path, both measured live against
    the real server before this function existed:

    * ``server.py:988`` routes on ``if self.path == '/'``, a LITERAL comparison.
      With ``?k=...`` still attached that misses, and the URL the LA types on
      their phone answers 404 instead of loading the IDE.
    * ``server.py:1009`` writes the unmatched path into the 404 BODY, so that
      404 handed the key straight back in the served bytes.

    Every other parameter is preserved verbatim rather than re-encoded: routes
    downstream read raw query values and a round-trip through parse/urlencode
    would silently rewrite their escaping.
    """
    head, separator, rest = (path or "").partition("?")
    if not separator:
        return path
    query, hash_sep, fragment = rest.partition("#")
    kept = []
    removed = False
    for pair in query.split("&"):
        name = pair.split("=", 1)[0]
        if urllib.parse.unquote_plus(name) == TOKEN_QUERY_KEY:
            removed = True
            continue
        kept.append(pair)
    if not removed:
        return path
    out = head
    survivors = "&".join(part for part in kept if part != "")
    if survivors:
        out += "?" + survivors
    if hash_sep:
        out += "#" + fragment
    return out


class PhoneAccessGate:
    """Armed on an exposed bind, absent on a loopback one.

    On loopback the gate is not merely permissive, it is DISARMED: no key is
    generated, no cookie is issued, and a request carrying a stale key from the
    phone behaves exactly like one carrying none. A second gate behind loopback
    would never be exercised and would rot.
    """

    def __init__(self, bind_host, token=None, session=None, key_store=None, arrivals=None):
        self.bind_host = bind_host or ""
        self.armed = is_exposed_host(self.bind_host)
        self._key_store = key_store
        #: The phone-arrival record (``phonearrival``) and this PC's own link
        #: addresses, which never count as a phone (``phonepresence``).
        self.arrivals, self.own_addresses = presence.record_for(arrivals), frozenset()
        if self.armed:
            #: Printed in the launcher window on every exposed start, and stable
            #: for the life of the process: regenerating it mid-run would
            #: silently invalidate the phone the LA had already set up.
            #:
            #: With a ``key_store`` it is stable for the life of the PC as well
            #: (``server/phonekey.py``), which is what lets the phone BOOKMARK
            #: it. The store is asked ONLY here and ONLY when armed, so a
            #: loopback start still creates no key and stores nothing: there is
            #: no door on loopback and a secret nothing uses is a secret to
            #: leak for free.
            self.token = token or self._token_from_store() or secrets.token_urlsafe(TOKEN_BYTES)
            #: What the browser carries afterwards. A SEPARATE string -- never
            #: the key -- so no response this server writes contains the key,
            #: not even in a Set-Cookie header.
            #:
            #: DERIVED from the key, never stored (tsguide-2 D5, by ruling): it
            #: survives a restart and off/on; Reset key ends it at once.
            self.session = session or presence.session_for(self.token)
        else:
            self.token = None
            self.session = None

    def _token_from_store(self):
        """This PC's stored key, or None when no store was handed over.

        The store never raises and never answers None (``phonekey`` mints one
        rather than fail), so the ``or`` after this in ``__init__`` is the
        no-store path and not a fallback for a broken disk.
        """
        if self._key_store is None:
            return None
        return self._key_store.token()

    def rearm(self, token):
        """Take a NEW key, and drop every session minted under the old one.

        This is "Reset key", and it mutates the gate IN PLACE rather than
        building a replacement, for one reason that matters: the live listener's
        handler class holds a reference to THIS object
        (``server/phonemode.py::_build_server``). A new gate would have to be
        wired in by rebuilding the listener, which drops every request in
        flight and takes the IDE away from the phone for as long as the socket
        takes to come back. Mutating the two strings is instantaneous, and the
        old key AND every cookie issued under it stop being accepted on the very
        next request -- which is the half of "reset" that actually protects
        anybody (ADR-126: the old key REFUSED, not merely a new one appearing).

        A disarmed gate has no key to reset and quietly stays disarmed: the
        caller above it (``PhoneMode.reset_key``) is the one that says so to the
        person, in words.
        """
        if not self.armed:
            return None
        self.token = token or secrets.token_urlsafe(TOKEN_BYTES)
        self.session = presence.session_for(self.token)
        self.arrivals.forget_sign_in()      # refused from now on: step 6 is no longer true
        return self.token

    # -------------------------------------------------------- authorising

    def authorize(self, path, headers=None):
        """Return ``(allowed, issue_session_cookie)`` for one request.

        Three ways in, one secret, all compared in constant time: the session
        cookie the browser already holds, the key in the URL the LA typed on
        their phone, or the key in a header for a programmatic caller. Anything
        else is refused -- including the very first page load, which is the
        whole point. Every admitted request is handed the cookie: its renewal.
        """
        if not self.armed:
            return True, False

        getter = getattr(headers, "get", None)

        def header(name):
            return getter(name) if getter is not None else None

        if self._cookie_matches(header("Cookie")):
            return True, True

        presented = self._token_in_query(path) or header(TOKEN_HEADER) or ""
        if _matches(presented, self.token):
            return True, True

        return False, False

    def _cookie_matches(self, cookie_header):
        for crumb in (cookie_header or "").split(";"):
            name, separator, value = crumb.partition("=")
            if separator and name.strip() == SESSION_COOKIE_NAME:
                if _matches(value.strip(), self.session):
                    return True
        return False

    @staticmethod
    def _token_in_query(path):
        query = urllib.parse.urlparse(path or "").query
        found = urllib.parse.parse_qs(query, keep_blank_values=True).get(TOKEN_QUERY_KEY)
        return found[0] if found else ""

    def set_cookie_value(self):
        """The Set-Cookie value handed to a caller that already proved the key."""
        if not self.armed:
            return ""
        return presence.cookie_header(SESSION_COOKIE_NAME, self.session)

    # ------------------------------------------------------------- speech

    def browse_url(self, port):
        """The URL the server should open on THIS machine.

        It follows the bound host, and when the gate is armed it carries the key
        -- otherwise the exposed launcher opens a browser straight onto its own
        403 and the IDE looks broken on the very machine running it.
        """
        url = "http://%s:%d/" % (browser_host(self.bind_host), port)
        if self.armed:
            url += "?%s=%s" % (TOKEN_QUERY_KEY, self.token)
        return url

    def phone_url(self, port, path="/"):
        """The URL to type on the phone, or None when the gate is disarmed.

        ``path`` exists because ONE key now opens TWO doors (slice
        phonemode-dash): the IDE answers at ``/`` and the loop dashboard
        answers at ``/dashboard.html``. Both URLs are built HERE, by this
        method, rather than by each caller pasting the same four-part format
        string together with its own path on the end -- a second copy of a URL
        that carries a credential is a second place for the credential to be
        assembled wrongly, and the one that gets it wrong shows a person a code
        that silently does not work.
        """
        if not self.armed:
            return None
        if not path.startswith("/"):
            path = "/" + path
        address = lan_ip()
        if not address:
            # Hyphen-joined deliberately: this is printed inside a 68-column
            # frame and the wrapper never breaks a word, so a placeholder with
            # spaces in it would be split across two lines and stop looking
            # like a URL at all.
            return "http://<your-wifi-ip>:%d%s?%s=%s" % (
                port, path, TOKEN_QUERY_KEY, self.token,
            )
        return "http://%s:%d%s?%s=%s" % (
            address, port, path, TOKEN_QUERY_KEY, self.token,
        )

    def banner_lines(self, port):
        """What the launcher window says at startup. ASCII only: this console is cp1252."""
        if not self.armed:
            return [
                "",
                "  HyperRelay IDE -- LOCAL: this machine only.",
                "  Nothing else on your wifi can reach it. To use the IDE from",
                "  your phone, close this and run Start_IDE_For_Phone_EXPOSED.bat.",
                "",
            ]
        rule = "=" * BANNER_WIDTH
        lines = [
            "",
            rule,
            "  EXPOSED -- the HyperRelay IDE is open to your whole wifi",
            rule,
        ]
        # Ruled strings, wrapped for the frame and never edited (see
        # ``wrap_to_width``): where they break is display, what they say is the
        # ruling.
        lines += wrap_to_width(CONSEQUENCE, indent="  ")
        lines += wrap_to_width(REACH, indent="  ")
        lines.append("")
        # The URL below is still this machine's WIFI address, deliberately, so
        # the label is what has to say the rest of the truth about it.
        lines += wrap_to_width(PHONE_URL_LABEL, indent="  ")
        lines.append("")
        lines += wrap_to_width(self.phone_url(port), indent="    ")
        lines.append("")
        lines += wrap_to_width(KEY_LIFETIME, indent="  ")
        lines += [
            "",
            "  Close this window to take the IDE back off your wifi.",
            "  For this machine only, run restart_server.bat instead.",
            rule,
            "",
        ]
        return lines

    def browser_open_lines(self, port):
        """What the console says as the PC's OWN browser tab is opened.

        THE COPY TRAP, and it is measured rather than imagined: on 2026-09-15 the
        LA typed ``127.0.0.1:8080/?k=...`` into their phone and got a refused
        connection. The door was not at fault -- the server was on every
        interface, ``lan_ip()`` resolved, and the banner's phone URL was right.
        They copied the address they could SEE, and the last address-shaped thing
        in that window was ``server.py``'s auto-open line, which fires a second
        and a half AFTER the banner has finished and carries the LOOPBACK url.

        A person copies the most recent address on screen, so the most recent
        address has to be the one that works. Two things change, both of them
        DISPLAY: the auto-open line now says whose browser that address is for,
        and on an exposed start the phone URL is reprinted under it, set apart,
        so it is last. ``PHONE_URL_LABEL`` and the URL are the SAME ruled string
        and the SAME ``phone_url`` the banner and the repeating reminder use, so
        the three forms cannot disagree.

        A DISARMED gate returns exactly the one line it printed before. The local
        launcher has no phone URL and must never grow one: an address there would
        be a promise the loopback bind refuses to keep.
        """
        opening = BROWSER_OPEN_PREFIX + self.browse_url(port)
        if not self.armed:
            return [opening]
        lines = [opening]
        lines += wrap_to_width(BROWSER_URL_IS_THIS_PC, indent="  ")
        lines.append("")
        lines += wrap_to_width(PHONE_URL_LABEL, indent="  ")
        lines.append("")
        lines += wrap_to_width(self.phone_url(port), indent="    ")
        lines.append("")
        return lines

    def reminder_lines(self, port=None):
        """The short form, repeated for as long as the window stays open.

        An exposed launcher left running for weeks is the failure that started
        all of this: the startup banner is long gone out of the scrollback by
        then, and so is the key.
        """
        if not self.armed:
            return []
        url = self.phone_url(port) if port else None
        # Every prose line carries the tag: these land interleaved with whatever
        # else the window is printing, so a continuation line without it is an
        # orphan. The URL gets a line of its own -- tagging it would push it past
        # the frame, and the URL is the one thing here that must not be wrapped.
        lines = wrap_to_width(CONSEQUENCE + " " + REACH, indent="[EXPOSED] ")
        if url:
            lines.append("[EXPOSED] Phone:")
            lines += wrap_to_width(url, indent="    ")
        else:
            lines.append("[EXPOSED] Key: " + self.token)
        return lines

    def start_reminder(self, interval_sec=REMINDER_INTERVAL_SEC, printer=_print_now, port=None):
        """Repeat the short warning every ``interval_sec``. Returns a stop callable.

        Disarmed gates start no thread at all and still return a callable, so
        the caller never branches on it.
        """
        stopped = threading.Event()
        if not self.armed:
            return stopped.set

        def loop():
            while not stopped.wait(interval_sec):
                for line in self.reminder_lines(port):
                    printer(line)

        threading.Thread(target=loop, daemon=True, name="phoneaccess-reminder").start()
        return stopped.set


class PhoneAccessMixin:
    """Wires a :class:`PhoneAccessGate` into an ``http.server`` handler.

    It overrides ``parse_request``, which every request of every verb passes
    through before ``handle_one_request`` dispatches to ``do_GET``/``do_POST``/
    anything added later. That is the single chokepoint: a gate placed on the
    individual ``do_*`` methods would be bypassed by construction the day a new
    verb is added.

    Mix it in FIRST -- ``class RelayHandler(PhoneAccessMixin, SimpleHTTPRequestHandler)``
    -- so a handler's own ``end_headers`` reaches this one through ``super()``.
    """

    #: Set on the handler class at startup. None or disarmed means no gate.
    phoneaccess_gate = None

    def parse_request(self):
        if not super().parse_request():
            return False

        gate = self.phoneaccess_gate
        armed = gate is not None and gate.armed
        arrived_path = self.path    # only the key check below reads the key
        self._phoneaccess_strip_credential()
        if httpgate.refuse_foreign_host(self, armed):   # any verb, before any route
            return False
        if not armed:
            return True
        allowed, issue_cookie = gate.authorize(arrived_path, self.headers)
        presence.note_request(self, gate, allowed)
        if not allowed:
            self.close_connection = True
            send_refusal(self)
            return False
        self._phoneaccess_set_cookie = bool(issue_cookie)
        return True

    def _phoneaccess_strip_credential(self):
        """Take the key off the request before any route, log or error page sees it.

        Runs whether the gate is armed or not: a phone bookmark carrying a stale
        key, reused against a LOCAL start, must behave exactly like the same URL
        without one -- which is what "identical with and without a token" means
        once the routing is included.
        """
        original = getattr(self, "path", None)
        if not original:
            return
        cleaned = strip_token(original)
        if cleaned == original:
            return
        self.path = cleaned
        line = getattr(self, "requestline", "") or ""
        if original in line:
            self.requestline = line.replace(original, cleaned, 1)

    def end_headers(self):
        """Add the headers this gate owns, then hand off down the MRO.

        ``Referrer-Policy`` is written first and unconditionally -- see the
        constant's note. ``Set-Cookie`` stays conditional: only a caller that
        just proved the key gets one.
        """
        self.send_header(REFERRER_POLICY_HEADER, REFERRER_POLICY)
        if getattr(self, "_phoneaccess_set_cookie", False):
            self._phoneaccess_set_cookie = False
            gate = self.phoneaccess_gate
            if gate is not None and gate.armed:
                self.send_header("Set-Cookie", gate.set_cookie_value())
        return super().end_headers()
