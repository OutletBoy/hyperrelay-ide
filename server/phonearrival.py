"""phonearrival -- when a phone first reached this PC, and when it first signed in.

The Tailscale guide in Settings has two steps the PC cannot check on its own:
"Open this address on your phone" and "Enter the phone key". Until this module
existed both said "Done" the moment an address existed, with no phone anywhere
near the PC -- an affordance promising something the system had not seen
happen. This is the record that lets them say "Done" only when it is true.

WHAT IS KEPT, STATED PLAINLY
----------------------------
Three times, and nothing else:

* ``reached_at`` -- the first request from ANOTHER DEVICE, admitted or refused.
  A phone that got as far as the door has reached this PC, key or no key.
* ``signed_in_at`` -- the first request from another device that PASSED the
  gate, by key or by the saved sign-in cookie. A bookmark counts exactly like a
  fresh scan, because to the gate it is the same thing.
* ``last_seen_at`` -- the LATEST request from another device that passed the
  gate (phonelink, plan D6). An open phone page asks the PC something every
  two seconds (the off-page watchdog in ``js/components/phone-mode-toggle.js``
  probes ``/api/health``), so a fresh time means the phone has the IDE open
  now; ``server/phonelink.py`` decides "fresh". Every admitted request is
  checked (one small socket call for the wifi address), because the same check
  is what tells ``phonelink`` which name the phone came in by.

No address, no key and no cookie is stored, and nothing is printed or logged:
the peer address is read, compared, and dropped inside one call. The times are
epoch MILLISECONDS so the page can hand them straight to a clock. They live in
memory for the life of the process -- a restart clears both, and the guide's
help line says so -- and ``forget_sign_in`` clears the second and third when
the key is reset, because a phone holding the old key is refused from that
moment on.

"ANOTHER DEVICE" MEANS NOT ONE OF THIS PC'S OWN ADDRESSES
--------------------------------------------------------
A loopback peer is this PC. So is a peer at ANY address this PC is known by --
the address the connection arrived on, the wifi address, and the Tailscale
address the server computed for its own link (ruling 4, 2026-09-22; the list
is gathered by ``server/phonepresence.py``). That is what the PC's own browser
looks like when it opens the phone address on its own wifi or Tailscale name,
and counting it would turn the phone steps green with no phone again. Anything
that does not parse, or a request whose own addresses are unknown, is not
counted: this record only ever makes a claim of "done", so its failure
direction is silence. The own addresses are consulted, never kept.

Only ``PhoneMode.state(loopback=True)`` hands the times out, behind the same
PC-only wall as the addresses. ``tests/test_phonearrival.py`` measures all of
it over real sockets.
"""

from __future__ import annotations

import ipaddress
import threading
import time


def _address(text):
    """``text`` as an address, IPv4-mapped IPv6 unwrapped; None if it is not one."""
    try:
        parsed = ipaddress.ip_address(str(text or "").strip().strip("[]"))
    except ValueError:
        return None
    mapped = getattr(parsed, "ipv4_mapped", None)
    return mapped if mapped is not None else parsed


def is_another_device(peer, own):
    """True only when ``peer`` is positively some device other than this PC.

    ``own`` is this PC's addresses: one string, or any iterable of them.
    """
    who = _address(peer)
    if who is None or who.is_loopback or who.is_unspecified:
        return False
    mine = {_address(a) for a in ((own,) if isinstance(own, str) else own)} - {None}
    return bool(mine) and who not in mine


class PhoneArrivals:
    """The two times. Thread-safe: every gated request on every listener reaches it."""

    def __init__(self, clock=time.time):
        self._clock = clock
        self._lock = threading.Lock()
        self._reached_ms = None
        self._signed_in_ms = None
        self._last_seen_ms = None

    def note(self, peer, own, signed_in):
        """Note one request. ``own`` is this PC's addresses (see
        ``is_another_device``), or a callable returning them, asked only while
        this request could still change a time. True when the request was
        counted as ANOTHER DEVICE that passed the gate. Never raises: this runs
        inside the gate, and a side effect of the gate must never become its
        failure."""
        try:
            now_ms = int(self._clock() * 1000)
            with self._lock:
                if self._reached_ms is not None and not signed_in:
                    return False
            if not is_another_device(peer, own() if callable(own) else own):
                return False
        except Exception:                        # noqa: BLE001 - see docstring
            return False
        with self._lock:
            if self._reached_ms is None:
                self._reached_ms = now_ms
            if signed_in:
                if self._signed_in_ms is None:
                    self._signed_in_ms = now_ms
                self._last_seen_ms = now_ms
        return bool(signed_in)

    def forget_sign_in(self):
        """Reset key was pressed: the phone is refused until it signs in again."""
        with self._lock:
            self._signed_in_ms = None
            self._last_seen_ms = None

    def snapshot(self):
        with self._lock:
            return {"reached_at": self._reached_ms, "signed_in_at": self._signed_in_ms,
                    "last_seen_at": self._last_seen_ms}


#: The one record every gate in this process reaches unless handed another. It
#: must outlive any one gate: turning phone mode off and on builds a new one.
ARRIVALS = PhoneArrivals()
