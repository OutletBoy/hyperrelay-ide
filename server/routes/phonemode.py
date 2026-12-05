"""phonemode.py -- the five routes behind the Phone mode switch.

    GET  /api/phonemode            what the panel renders
    GET  /api/phonemode/qr?which=  the scannable code, as SVG
    POST /api/phonemode/on         open the second listener
    POST /api/phonemode/off        close it and forget the key
    POST /api/phonemode/reset      change the key; the old one is refused

THE PHONE USES THIS SURFACE EXACTLY AS THE PC DOES (phoneparity, 2026-09-23)
---------------------------------------------------------------------------
The LA: "phone mode should have no restrictions, it should act just like the
desktop mode." Until then every route here refused a caller that was not on
this machine. They no longer ask where the caller is: a phone that got this
far showed the phone key at the door (``server/phoneaccess.py``), which is the
proof that it is the LA's, and the code it can fetch carries that same key.
What a phone can now do that it could not -- turn phone mode off under itself,
make a new key -- the PAGE asks about first, in plain words
(``js/components/phone-mode-toggle.js``); a new key made on the phone hands
that phone its new sign-in in the same answer, so it is not locked out.

No saved-key route tells the phone from the PC: settingslift S4 removed
``GET /api/agents/key`` (D3 of the plan), the one that did, for both alike.
``is_loopback_caller`` below is kept as the wall for any route that must be
this PC's alone; no route calls it today.

BEING THE LA'S DEVICE IS NOT THE SAME AS BEING THIS IDE
-------------------------------------------------------
A web page open in a browser on this PC -- or on the phone -- reaches these
routes the same way the IDE's own page does. Two separate things therefore
have to be refused it, and refusing one does nothing whatever about the other:

1. READING the answer. Nothing here writes ``Access-Control-Allow-Origin``, so
   a page on another origin cannot read what comes back -- and what comes back
   on two of these routes carries the key. That is why this module sends its
   own JSON rather than the shared helper, which writes that header on every
   response it makes.
2. THE REQUEST HAPPENING AT ALL. This is the half that is easy to miss. A
   cross-origin POST with no unusual headers is a CORS *simple* request: the
   browser sends it with no preflight to refuse, and the server acts on it
   before anyone reads anything. A page could press the on-switch and simply
   not care what came back. So every non-GET route below refuses a request
   whose ``Origin`` says it came from somewhere that is not this server.

``Origin`` is only ever refused when it is PRESENT. A request without one is
not a browser -- curl, the probes, the launchers -- and a browser is the only
thing this guard is about. ``Sec-Fetch-Site`` is read as a SECOND check and
never as a substitute, because it is newer than ``Origin`` and a client that
omits it must not thereby be trusted more.

``tests/test_phonemode.py`` and ``tests/test_phoneparity.py`` pin both
polarities: the phone is answered, a foreign page is refused.

>>> THE ORIGIN CHECK MOVED OUT OF THIS FILE ON 2026-09-16. <<<
It was written here for these two routes and it is now
``server/origin_guard.py``, wired into ``do_GET``/``do_POST``/``do_DELETE``/
``do_OPTIONS`` so that EVERY route gets it -- these two were never the only
ones a foreign page could reach. What is imported below is that same check;
nothing about the behaviour of this module's own routes changed, and the
shared one additionally recognises the LAN address an exposed bind answers
on, which loopback-only routes never see.
"""
from __future__ import annotations

import ipaddress
import json

from server.phonemode import NOT_FROM_THIS_PAGE, NOTHING_TO_SHOW, QR_KINDS
from server.phonearrival import is_another_device
from server.phonepresence import own_addresses
from server.origin_guard import request_is_from_another_page as _from_another_page
from server.routes.shared_state import state as shared_state

PREFIX = "/api/phonemode"



def _send_json(handler, data, status=200):
    """This module's own JSON write, kept for ``no-store``.

    It was written because ``server/routes/handler_utils.send_json_response``
    put ``Access-Control-Allow-Origin: *`` on everything it sent, and two of
    these routes answer with the key in the body -- so that header handed the
    key to any page in the browser that asked. **That header is gone from the
    whole tree as of 2026-09-16**, so this is no longer the only safe sender;
    it stays because of the line below it.

    ``no-store`` for the same reason the code endpoint sets it: the key in
    this body stops being true the moment the switch is flipped.
    """
    payload = json.dumps(data).encode("utf-8")
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json")
    handler.send_header("Cache-Control", "no-store")
    handler.send_header("Content-Length", str(len(payload)))
    handler.end_headers()
    handler.wfile.write(payload)


def _send_json_error(handler, message, status=500):
    _send_json(handler, {"ok": False, "error": str(message)}, status=status)


def is_loopback_caller(handler):
    """True only when this request came from the machine the IDE runs on.

    No route calls it since settingslift S4 removed ``GET /api/agents/key``
    (plan D3) for the PC and the phone alike; tests/test_keywall.py keeps it
    honest for the next route that needs it. Fails closed: an address that will not parse -- or a handler with no peer
    at all -- is NOT this machine, so an unusual shape refuses rather than
    admits.
    """
    peer = getattr(handler, "client_address", None) or ()
    address = peer[0] if peer else ""
    try:
        return bool(ipaddress.ip_address(str(address).strip("[]")).is_loopback)
    except ValueError:
        return False


def _phone_mode():
    return getattr(shared_state, "phone_mode", None)


def _say_who_asked(handler, mode, payload):
    """``payload`` plus ``at_this_pc``: False only when the connection itself
    is positively another device (the same test the arrival record uses,
    ``server/phonearrival.py`` ``is_another_device``), True otherwise.

    It changes what the page SHOWS, never what the caller may DO: the
    Tailscale guide draws the code to scan only on the PC, because on the
    phone it is a picture of the screen the person is holding (phoneview;
    SUPERVISOR ruling 2026-09-24). Every field of the state is the same for
    both. A peer that will not parse reads as this PC, so the only cost of an
    odd shape is a code shown where it is not needed.
    """
    try:
        peer = (getattr(handler, "client_address", None) or ("",))[0]
        local = handler.connection.getsockname()[0]
        elsewhere = is_another_device(peer, own_addresses(mode.gate, local))
    except Exception:                            # noqa: BLE001 - see docstring
        elsewhere = False
    payload["at_this_pc"] = not elsewhere
    return payload


def _refuse_another_page(handler):
    _send_json_error(handler, NOT_FROM_THIS_PAGE, status=403)
    return True


# --------------------------------------------------------------------- GET


def handle_get(handler, path, query) -> bool:
    if path == PREFIX + "/qr":
        return _get_qr(handler, query)
    if path == PREFIX:
        return _get_state(handler)
    return False


def _get_qr(handler, query) -> bool:
    """The code, as SVG.

    Served to the phone as to the PC: the code carries the key the phone
    already showed to get here.

    A ``which`` this module does not draw is a 404 rather than a fallback to
    the wifi code: a person who asked for the code that works away from home
    must never be handed the one that only works inside the house.
    """
    mode = _phone_mode()
    if mode is None or not mode.is_on:
        _send_json_error(handler, NOTHING_TO_SHOW, status=404)
        return True
    which = (query.get("which") or ["wifi"])[0]
    if which not in QR_KINDS:
        _send_json_error(handler, NOTHING_TO_SHOW, status=404)
        return True
    svg = mode.qr_for(which)
    if not svg:
        _send_json_error(handler, NOTHING_TO_SHOW, status=404)
        return True
    payload = svg.encode("utf-8")
    handler.send_response(200)
    handler.send_header("Content-Type", "image/svg+xml; charset=utf-8")
    # The key inside this picture changes every time the switch is flipped, so
    # a cached copy is a picture of a door that is no longer there.
    handler.send_header("Cache-Control", "no-store")
    handler.send_header("Content-Length", str(len(payload)))
    handler.end_headers()
    handler.wfile.write(payload)
    return True


def _get_state(handler) -> bool:
    mode = _phone_mode()
    if mode is None:
        _send_json_error(handler, NOTHING_TO_SHOW, status=404)
        return True
    _send_json(handler, _say_who_asked(handler, mode, mode.state(loopback=True)))
    return True


# -------------------------------------------------------------------- POST


def handle_post(handler, path) -> bool:
    if path not in (PREFIX + "/on", PREFIX + "/off", PREFIX + "/reset"):
        return False
    # Being the LA's device is not being this IDE. See the module docstring:
    # without this, a page in the browser presses the switch and never needs
    # to read the answer.
    if _from_another_page(handler):
        return _refuse_another_page(handler)
    mode = _phone_mode()
    if mode is None:
        _send_json_error(handler, NOTHING_TO_SHOW, status=404)
        return True
    # Reset is on the same guards as the switch itself, and for a sharper
    # reason than either: it answers with the NEW key in the body, so a page on
    # another origin that could reach it would be handed the credential it just
    # forced a rotation of. It is a POST for the other half -- a GET that
    # changed the key could be fired by an <img> tag.
    verb = {
        PREFIX + "/on": mode.turn_on,
        PREFIX + "/off": mode.turn_off,
        PREFIX + "/reset": mode.reset_key,
    }[path]
    result = verb()
    payload = mode.state(loopback=True)
    payload["ok"] = bool(result.get("ok"))
    payload["problem"] = result.get("problem") or ""
    _send_json(handler, _say_who_asked(handler, mode, payload))
    return True
