"""The IDE's front door: who may knock, what a refusal does to the
connection, and which files a URL may name.

Three rules, one module (httpgate, 2026-09-27; plan
docs/PLANS/rebuild-engine/2026-09-27-httpgate-no-web-page-gets-past-the-ides-front-door.md):

1. a request whose body went unread closes its connection (below);
2. the IDE answers only to its own addresses -- the ``Host`` section;
3. a URL names a file only inside its folder, and never in ``relay/`` -- the
   paths section.

>>> A REQUEST WHOSE BODY WAS NOT READ MUST NOT LEAVE THE CONNECTION OPEN. <<<

The server speaks HTTP/1.1 (``server.py`` ``RelayHandler.protocol_version``),
so a connection outlives its request. The next request is read from wherever
the last one's body ENDED -- and if the handler answered without reading that
body, the body is parsed as the next request. Until httpgate (2026-09-27) the
origin guard refused a foreign page's POST before reading it, the refusal
carried a ``Content-Length`` and so kept the connection, and the body -- a
complete second request carrying no ``Origin`` -- walked past the guard to
``/api/terminal``. Any page the person visited could run a command.

Two layers, each able to stop it alone:

* every refusal a foreign page can trigger says ``Connection: close``
  (``origin_guard.refuse_another_page``, the phone door's refusal); and
* ``BodyGuardMixin`` -- the structural one. It counts the body bytes each
  request's handler actually read, and closes the connection after any request
  whose body was not read exactly: an early refusal in any of the 100+ route
  sites that validate before they read, a GET that carried a body, a
  ``Transfer-Encoding`` body (nothing here decodes one), two ``Content-Length``
  headers, or one that does not parse. A census of refusal sites decays the day
  a route is added; this does not.

``tests/test_httpgate.py`` proves both over a real socket.
"""
import os


class _CountingReader:
    """The request's input stream, counting the bytes a handler reads from it.

    Everything not overridden is delegated, so a route that hands the stream
    to ``json.load`` or ``cgi.FieldStorage`` reads through it unchanged.
    """

    def __init__(self, raw):
        self._raw = raw
        self.count = 0

    def read(self, size=-1):
        data = self._raw.read(size)
        self.count += len(data or b"")
        return data

    def read1(self, size=-1):
        data = self._raw.read1(size)
        self.count += len(data or b"")
        return data

    def readline(self, size=-1):
        data = self._raw.readline(size)
        self.count += len(data or b"")
        return data

    def readlines(self, hint=-1):
        lines = self._raw.readlines(hint)
        self.count += sum(len(line) for line in lines)
        return lines

    def readinto(self, buffer):
        read = self._raw.readinto(buffer)
        self.count += read or 0
        return read

    def __iter__(self):
        return self

    def __next__(self):
        line = self.readline()
        if not line:
            raise StopIteration
        return line

    def __getattr__(self, name):
        return getattr(self._raw, name)


def expected_body_length(headers):
    """The body length the headers promise, or ``None`` when they promise
    nothing this server can trust (``Transfer-Encoding``, two lengths, a
    length that is not a non-negative integer)."""
    if headers is None:
        return 0
    if headers.get_all("Transfer-Encoding"):
        return None
    lengths = headers.get_all("Content-Length") or []
    if not lengths:
        return 0
    if len(lengths) != 1:
        return None
    text = lengths[0].strip()
    if not text.isdigit():
        return None
    return int(text)


class BodyGuardMixin:
    """Close the connection after any request whose body was not read exactly.

    Sits between the phone door and ``SimpleHTTPRequestHandler`` in
    ``RelayHandler``'s bases, so it wraps the stream after the headers are
    parsed and settles after the handler returns -- whoever answered.
    """

    def parse_request(self):
        self._bodyguard_reader = None
        if not super().parse_request():
            return False
        self._bodyguard_expected = expected_body_length(getattr(self, "headers", None))
        self._bodyguard_reader = _CountingReader(self.rfile)
        self.rfile = self._bodyguard_reader
        return True

    def handle_one_request(self):
        try:
            super().handle_one_request()
        finally:
            self._bodyguard_settle()

    def _bodyguard_settle(self):
        reader = getattr(self, "_bodyguard_reader", None)
        if reader is None:
            return
        self._bodyguard_reader = None
        self.rfile = reader._raw
        expected = getattr(self, "_bodyguard_expected", None)
        if expected is None or reader.count != expected:
            self.close_connection = True


# ------------------------------------------------------------------ the Host
#
# >>> A PAGE ON A REBOUND NAME IS SAME-ORIGIN, SO ONLY THE HOST CAN TELL. <<<
# DNS rebinding: a page is served from a name the attacker owns, on this IDE's
# port, and the name is then re-pointed at 127.0.0.1. The browser honestly
# sends ``Host: evil.example:<port>`` and treats every call as same-origin, so
# no Origin check and no missing CORS header stops it READING what the static
# branch serves -- ``relay/roster.json`` and ``relay/config.json`` included.
# The attacker never controls the Host header's VALUE: it is the name they
# own. So the IDE answers only to names and addresses that are its own.

#: Said to whoever sent a Host this IDE does not answer to. It names no host,
#: so a reflected value never reaches a page.
REFUSED_HOST = (
    "This IDE only answers at its own address: http://localhost or "
    "http://127.0.0.1 on this PC, or the phone link the IDE shows. This "
    "request used a different address, so nothing was done."
)


def host_of(value):
    """The host part of a ``Host`` value (or an authority), lower-case and
    unbracketed, or ``None`` when it will not parse.

    ``[::1]:8080`` -> ``::1``; ``localhost:8080`` -> ``localhost``. A port, when
    present, must be digits; an unbracketed value with more than one colon, a
    userinfo ``@``, whitespace or a path are all ``None``.
    """
    text = (value or "").strip()
    if not text or any(ch in text for ch in " \t@/\\?#"):
        return None
    if text.startswith("["):
        close = text.find("]")
        if close < 0:
            return None
        host, rest = text[1:close], text[close + 1:]
        if rest and not (rest.startswith(":") and rest[1:].isdigit()):
            return None
    elif text.count(":") == 1:
        host, port = text.split(":")
        if not port.isdigit():
            return None
    elif ":" in text:
        return None
    else:
        host = text
    host = host.lower()
    return host or None


def host_is_allowed(host, local, extra_addresses=(), extra_names=()):
    """Is ``host`` (from ``host_of``) one this listener answers to?

    Always: every spelling of loopback (``localhost``, ``127.0.0.1``,
    ``[::1]``), and the address the connection actually ARRIVED on (asked of
    the kernel, so a rebound name can never equal it). Plus whatever the
    caller passes -- the phone door passes its wifi address and its Tailscale
    name only while it is armed. Pure, so the loop dashboard can reuse it.
    """
    from server.origin_guard import is_loopback_host, same_address, strip_scope

    if not host:
        return False
    if is_loopback_host(host):
        return True
    if same_address(strip_scope(host), local):
        return True
    if any(same_address(strip_scope(host), strip_scope(a)) for a in extra_addresses if a):
        return True
    return host.rstrip(".") in {n.lower().rstrip(".") for n in extra_names if n}


def door_extras(local, armed):
    """``(addresses, names)`` the door answers to beyond loopback and the
    arrival address: nothing unless the phone door is armed, then the wifi
    address and the Tailscale name the phone link uses -- that name only on
    the Tailscale interface that vouched for it (origin_guard)."""
    if not armed:
        return (), ()
    from server.origin_guard import names_answered_on
    return (_lan_ip(),), tuple(names_answered_on(local))


def host_verdict(handler, armed):
    """``True`` when the request's Host (and an absolute-form target's
    authority) name this listener."""
    from urllib.parse import urlsplit

    from server.origin_guard import local_address

    headers = getattr(handler, "headers", None)
    values = (headers.get_all("Host") or []) if headers is not None else []
    if len(values) != 1:
        return False                            # missing, or two of them
    hosts = [host_of(values[0])]
    target = getattr(handler, "path", "") or ""
    if not target.startswith("/"):
        try:
            hosts.append(host_of(urlsplit(target).netloc))
        except ValueError:
            return False
    local = local_address(handler)
    if all(host_is_allowed(h, local) for h in hosts):
        return True
    addresses, names = door_extras(local, armed)
    return all(host_is_allowed(h, local, addresses, names) for h in hosts)


def refuse_and_close(handler, status, message):
    """One plain-text refusal that ENDS the connection (see the module note)."""
    body = message.encode("utf-8")
    handler.close_connection = True
    try:
        handler.send_response(status)
        handler.send_header("Content-Type", "text/plain; charset=utf-8")
        handler.send_header("Content-Length", str(len(body)))
        handler.send_header("Connection", "close")
        handler.end_headers()
        if getattr(handler, "command", "") != "HEAD":
            handler.wfile.write(body)
    except Exception:
        pass                                    # the socket went away; still refused
    return True


def refuse_foreign_host(handler, armed):
    """``True`` (and the refusal sent) when the Host is not this IDE's.

    Called from the phone door's ``parse_request`` -- the one chokepoint every
    request of every verb passes before any route.
    """
    if host_verdict(handler, armed):
        return False
    _log_host_refusal(handler)
    return refuse_and_close(handler, 403, REFUSED_HOST)


def _log_host_refusal(handler):
    """ONE console line, in the origin guard's shape (phoneparity D1): the
    method, the PATH (never the query -- a phone's first request carries the
    key there), the KIND of host and why. Never the host itself."""
    from urllib.parse import urlsplit

    from server.origin_guard import origin_kind

    headers = getattr(handler, "headers", None)
    values = (headers.get_all("Host") or []) if headers is not None else []
    kind = origin_kind(host_of(values[0]) or "") if len(values) == 1 else "none"
    try:
        path = urlsplit(getattr(handler, "path", "") or "").path or "?"
    except ValueError:
        path = "?"
    method = str(getattr(handler, "command", "") or "?")
    print("[httpgate] refused %s %s: kind=%s -- not an address this IDE answers to"
          % (method, path[:200], kind), flush=True)


# ------------------------------------------------------------------ the paths
#
# >>> A URL PATH NAMES A FILE ONLY INSIDE ITS FOLDER, AND NEVER IN relay/. <<<
# The static branch served ANY file under the app folder -- ``relay/`` with the
# saved keys included -- and a drive path (``/C:/Windows/win.ini``) made
# ``os.path.join`` drop the folder altogether. ``/project/`` compared strings
# (``/project/..%2fproject-old/x`` walked into a sibling), and
# ``/relay/attachments/`` did not check at all. Every one now goes through
# ``server/pathguard.py``'s component-wise, link-resolving ``is_within``.
#
# >>> A REQUESTED PATH IS JUDGED ON ITS TEXT BEFORE THE DISK IS TOUCHED. <<<
# Resolving a path (``os.path.realpath``) OPENS it. A network-share path
# joined onto a folder replaces the folder, and resolving it makes this PC
# reach out to that machine and offer it the person's Windows login. So a
# path naming another machine, a drive or a device is refused on its text,
# containment is checked lexically, and links are resolved only for a path
# already inside (``_inside``).

#: Top-level folders no URL may read. ``relay/`` holds the saved keys
#: (``roster.json``, ``config.json``) and every chat; the IDE reads it through
#: its API, never as a file. Compared case-folded: Windows folds case.
PRIVATE_TOP = ("relay",)

NOT_SERVED = "This file is not served."

#: Windows opens a DEVICE, not a file, for these names -- in any folder, in
#: any letter case, with any extension (``nul.png``), once trailing spaces are
#: dropped. The set is closed: Microsoft's naming rules fix it (CON, PRN, AUX,
#: NUL, COM0-9, LPT0-9 and their superscript 1-3 forms, CONIN$, CONOUT$), and
#: tests/test_httpgate.py holds it to the running Python's own ntpath list.
_DEVICE_NAMES = frozenset(
    {"con", "prn", "aux", "nul", "conin$", "conout$"}
    | {port + n for port in ("com", "lpt") for n in "0123456789\u00b9\u00b2\u00b3"}
)

#: The device rule is Windows'; elsewhere ``aux.c`` is an ordinary file.
DEVICE_NAMES_REFUSED = os.name == "nt"


def names_a_device(relative):
    """True when any part of ``relative`` (``/``-separated) is a device name:
    the part up to its first dot, spaces trimmed (``nul.``, ``NUL .txt``,
    ``nul.tar.gz`` and ``Com1`` all are; ``COM10`` and ``nullable`` are not).
    Text only -- nothing on disk is touched."""
    for part in (relative or "").split("/"):
        if part.split(".", 1)[0].strip(" ").lower() in _DEVICE_NAMES:
            return True
    return False


def clean_relative(url_path):
    """The relative path a static URL path names, or ``None`` when it may not
    name a file at all.

    Refused: an encoded separator (``%2f``, ``%5c``), a ``..`` segment, a
    segment with ``:`` (a drive, or an NTFS stream such as ``::$DATA``), a NUL,
    and on Windows a device name (``names_a_device``). ``/`` alone is
    ``index.html``.
    """
    from urllib.parse import unquote

    lowered = url_path.lower()
    # Checked on the raw text and decoded ONCE, on purpose: the server serves
    # what one decode names, so a "%252f" decodes to a literal "%2f" in a name,
    # never to a separator.
    if "%2f" in lowered or "%5c" in lowered:
        return None
    text = unquote(url_path).replace("\\", "/")
    if "\0" in text:
        return None
    segments = [s for s in text.split("/") if s not in ("", ".")]
    if any(s == ".." or ":" in s for s in segments):
        return None
    if DEVICE_NAMES_REFUSED and names_a_device("/".join(segments)):
        return None
    return "/".join(segments) or "index.html"


def is_private(relative):
    # Windows drops trailing dots and spaces from a name: "relay. " IS relay.
    first = (relative or "").split("/", 1)[0].strip().rstrip(". ").lower()
    return first in PRIVATE_TOP


def _inside(root, candidate):
    """Inside ``root`` lexically first (no disk touched), then with links
    resolved: a link inside the folder may still point out of it."""
    from server.pathguard import is_within, is_within_lexical

    return is_within_lexical(root, candidate) and is_within(root, candidate)


def _ide_relay_dir():
    """The IDE's live ``relay/`` folder (``server.workspace.RELAY_DIR``, set at
    start-up), or ``None`` before it is set."""
    try:
        from server import workspace
    except Exception:
        return None
    return getattr(workspace, "RELAY_DIR", None) or None


def _private_or_ide_relay(root, candidate):
    """Does ``candidate`` (already inside ``root``) land, links resolved, in a
    private folder at the top of ``root`` -- or in the IDE's own live
    ``relay/`` wherever that lies? A folder opened ABOVE the IDE's (the
    desktop, a drive) holds it as ``<ide folder>/relay``, which no text rule
    about the first path part can see."""
    from server.pathguard import is_within

    if any(is_within(os.path.join(root, top), candidate) for top in PRIVATE_TOP):
        return True                         # a link that lands in relay/ anyway
    relay = _ide_relay_dir()
    return bool(relay) and is_within(relay, candidate)


def _contained(root, relative):
    """``root/relative`` when it is a file inside ``root`` and outside every
    private folder, else ``None``."""
    if not root or relative is None:
        return None
    candidate = os.path.join(root, *relative.split("/"))
    if not _inside(root, candidate) or _private_or_ide_relay(root, candidate):
        return None
    return candidate if os.path.isfile(candidate) else None


def static_file(raw_path, roots):
    """``(status, relative, file)`` for a static GET: 200 with the file to
    serve (the first root that has it), 403 for a path that may not name a
    file, 404 for one that names nothing."""
    from urllib.parse import urlsplit

    try:
        url_path = urlsplit(raw_path).path or "/"
    except ValueError:
        return 403, None, None
    relative = clean_relative(url_path)
    if relative is None or is_private(relative):
        return 403, relative, None
    for root in roots:
        found = _contained(root, relative)
        if found:
            return 200, relative, found
    return 404, relative, None


def attachment_file(raw_path, attachments_dir):
    """The file ``/relay/attachments/<name>`` names inside the attachments
    folder, or ``None``."""
    import os
    from urllib.parse import urlsplit

    try:
        url_path = urlsplit(raw_path).path
    except ValueError:
        return None
    relative = clean_relative(url_path[len("/relay/attachments/"):])
    if not relative or not attachments_dir:
        return None
    candidate = os.path.join(attachments_dir, *relative.split("/"))
    if _inside(attachments_dir, candidate) and os.path.isfile(candidate):
        return candidate
    return None


def project_path(raw_path, project_root):
    """The path ``/project/<path>`` names, when it lies inside the project;
    else ``None``.

    Encoded separators are ACCEPTED here, unlike the static branch: the IDE's
    own pages build these URLs with ``encodeURIComponent(path)``, which turns
    every ``/`` into ``%2F`` (``js/components/editor-pane.js``,
    ``format-pipeline.js``, ``tool-result.js``, ``tool-widget.js``), and those
    paths are project-relative. Refused on the text, before any file-system
    call: a rooted or absolute path, one that starts with two slashes of
    either kind (another machine, a device), any ``:`` (a drive, a
    drive-relative path, an NTFS stream), and on Windows a device name in any
    part (``nul.png``, ``a/COM1``). Then containment lexically, then a
    ``relay/`` at the top of the project (the IDE's own folder opened as the
    project keeps its saved keys there), then with links resolved
    (``_inside``) and nowhere in a private folder (``_private_or_ide_relay``).
    """
    from urllib.parse import unquote, urlsplit

    from server.pathguard import is_within_lexical

    try:
        url_path = urlsplit(raw_path).path
    except ValueError:
        return None
    relative = unquote(url_path[len("/project/"):]).replace("\\", "/")
    if not project_root or not relative or "\0" in relative or ":" in relative:
        return None
    if relative.startswith("/"):
        return None
    if DEVICE_NAMES_REFUSED and names_a_device(relative):
        return None
    candidate = os.path.normpath(os.path.join(project_root, *relative.split("/")))
    if not is_within_lexical(project_root, candidate):
        return None
    if is_private(os.path.relpath(candidate, project_root).replace(os.sep, "/")):
        return None
    if not _inside(project_root, candidate) or _private_or_ide_relay(project_root, candidate):
        return None
    return candidate


def not_found_page(relative):
    """The static 404 body. The path is escaped: it is the requester's text,
    and unescaped it would run as script on the IDE's own origin."""
    import html
    return ("<h1>404 Not Found</h1><p>File not found: %s</p>"
            % html.escape(relative or "")).encode("utf-8")


def _lan_ip():
    """This PC's wifi address (a seam, so a test can pin it)."""
    from server.phoneaccess import lan_ip
    return lan_ip()
