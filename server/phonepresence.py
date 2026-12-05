"""phonepresence -- the phone's saved sign-in, and noting that a phone arrived.

Two pieces the phone gate (``server/phoneaccess.py``) reaches in one call each,
kept here so the gate itself stays the size it was (ruling 2, 2026-09-22).

THE SAVED SIGN-IN (tsguide-2, plan D5)
--------------------------------------
The cookie a phone carries after it has shown the key is ``session_for(key)``:
an HMAC-SHA256 of a fixed label, keyed by the key. It is never stored, and
nothing in it gives the key back. The same key always gives the same value, so
the sign-in survives a restart and phone mode off/on exactly as the bookmark
does; Reset key makes a new key and so a new value, and every old cookie is
refused on the next request (ADR-126). It lasts 30 days unused and is handed
out again on every request it admits, so a phone in regular use never rescans.

NOTING AN ARRIVAL (plan D1, D7; ruling 4)
-----------------------------------------
``note_request`` hands the arrival record (``server/phonearrival.py``) one
request's peer, and a way to ask for every address THIS PC is known by: the
address the connection arrived on, the wifi address (``lan_ip``), and the
addresses the server computed for its own links (``remember_own_addresses``,
called by ``PhoneMode.urls``: the Tailscale address). A request from any of
those, or from loopback, is this PC and is never noted. Nothing here keeps or
logs the address of the device that connected; the PC's own addresses live on
the gate, never in the record, which holds three times and nothing else.

An admitted request from another device is also handed to
``server/phonelink.py::note_host``, which compares the name the phone asked for
with this PC's current Tailscale name (plan D4). (``is_this_pc``, which let
the phone-only refusals tell this PC from a phone, went with those refusals:
phoneparity, 2026-09-23.)
"""

from __future__ import annotations

import base64
import hashlib
import hmac

from server.phonearrival import ARRIVALS

#: The fixed label the session is hashed from. Changing it signs every phone
#: out once, which is what a version bump is for; it is never a secret.
SESSION_LABEL = b"hyperrelay-phone-session-v1"

#: 30 days unused. Renewed on every admitted request; Reset key ends it at once.
SESSION_MAX_AGE_SEC = 30 * 24 * 60 * 60

#: What a caller that is not at this PC is told about the phone: nothing.
NOT_SEEN = {"reached_at": None, "signed_in_at": None, "last_seen_at": None}


# ------------------------------------------------------------ the sign-in


def session_for(token):
    """The sign-in cookie's value for ``token``: a keyed hash, never stored."""
    digest = hmac.new(str(token).encode("utf-8"), SESSION_LABEL, hashlib.sha256).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def cookie_header(name, session):
    """The Set-Cookie value for a caller that proved the key."""
    return "%s=%s; Path=/; Max-Age=%d; HttpOnly; SameSite=Lax" % (
        name, session, SESSION_MAX_AGE_SEC)


# ------------------------------------------------------------- the record


def record_for(arrivals=None, gate=None):
    """The arrival record to use: the one handed in, else the gate's, else the
    process-wide one. It must outlive any one gate: off/on builds a new gate."""
    if arrivals is not None:
        return arrivals
    held = getattr(gate, "arrivals", None)
    return held if held is not None else ARRIVALS


def seen_for(record, loopback):
    """The times for a caller at this PC; blanks for anyone else."""
    return record.snapshot() if loopback else dict(NOT_SEEN)


def remember_own_addresses(gate, *addresses):
    """The server computed ``addresses`` for its own links, so they are this
    PC: the gate stops counting a request from any of them as a device."""
    known = frozenset(str(a) for a in addresses if a)
    if gate is not None and known:
        gate.own_addresses = frozenset(getattr(gate, "own_addresses", ())) | known


def own_addresses(gate, local):
    """Every address this PC is known by, for one request that arrived on ``local``."""
    from server.phoneaccess import lan_ip    # at call time: phoneaccess imports this module
    return (local, lan_ip()) + tuple(getattr(gate, "own_addresses", ()))


def note_request(handler, gate, signed_in):
    """Tell the gate's record a request arrived; it keeps only the time.

    Both addresses come from the kernel -- the peer, and the address the
    connection arrived on -- and neither is kept. Never raises: a broken peer
    is answered exactly as it was before this record existed.
    """
    record = getattr(gate, "arrivals", None)
    if record is None:
        return
    try:
        peer = (getattr(handler, "client_address", None) or ("",))[0]
        local = handler.connection.getsockname()[0]
    except Exception:                            # noqa: BLE001 - see docstring
        return
    if record.note(peer, lambda: own_addresses(gate, local), signed_in):
        from server.phonelink import note_host   # at call time: phonelink imports this module
        note_host(handler, gate)
