"""localvoice.py -- the routes behind Settings > Speech's PC voice.

    GET  /api/localvoice            what the setup guide paints
    GET  /api/localvoice/voices     the PC voices, once a voice is downloaded
    POST /api/localvoice/speak      {text, voice, speed} -> one reply part as WAV
    POST /api/localvoice/played     the test sentence played on the asking device
    POST /api/localvoice/install    install the engine (the guide named the size)
    POST /api/localvoice/download   download the voice (the guide named the size)
    POST /api/localvoice/cancel     stop the running install or download
    POST /api/localvoice/remove     delete the PC voice's folder

The phone reaches these exactly as the PC does, through the phone key at the
door (``server/phoneaccess.py``); the engine itself has no port, so this is
the only way to it. Which device asked (the PC or the phone) decides only
which test-sentence step turns green -- the same test the Tailscale guide
uses (``server/routes/phonemode.py`` ``_say_who_asked``). A foreign web page
is refused by ``server/origin_guard.py`` before any handler here runs.

Plan: docs/PLANS/ide-phone/2026-09-22-localvoice-a-free-pc-voice-for-desktop-and-phone.md
"""

from server import localvoice
from server.phonearrival import is_another_device
from server.phonepresence import own_addresses
from server.routes.handler_utils import read_json_body, send_json_response
from server.routes.shared_state import state as shared_state

PREFIX = "/api/localvoice"
# Each job's whole route, matched exactly (no prefix compare): POST <PREFIX>/<verb>.
_JOB_ROUTES = {PREFIX + "/" + verb: verb for verb in ("install", "download", "cancel", "remove")}


def _phone_mode():
    return getattr(shared_state, "phone_mode", None)


def _device(handler):
    """'phone' only when the connection is positively another device."""
    mode = _phone_mode()
    if mode is None:
        return "pc"
    try:
        peer = (getattr(handler, "client_address", None) or ("",))[0]
        local = handler.connection.getsockname()[0]
        return "phone" if is_another_device(peer, own_addresses(mode.gate, local)) else "pc"
    except Exception:                            # noqa: BLE001 - odd shape reads as this PC
        return "pc"


def _status(handler, extra=None):
    mode = _phone_mode()
    payload = localvoice.service().status(_device(handler), bool(mode is not None and mode.is_on))
    payload["ok"] = True
    if extra:
        payload.update(extra)
    return payload


def handle_get(handler, path, query) -> bool:
    if path == PREFIX:
        send_json_response(handler, _status(handler))
        return True
    if path == PREFIX + "/voices":
        send_json_response(handler, {"ok": True, "voices": localvoice.service().voices()})
        return True
    return False


def _speak(handler):
    body = read_json_body(handler)
    if body is None:
        return True
    try:
        audio = localvoice.service().speak(body.get("text"), str(body.get("voice") or ""),
                                           body.get("speed", 1.0))
    except localvoice.EngineError as exc:
        send_json_response(handler, {"ok": False, "error": exc.message}, status=exc.status)
        return True
    handler.send_response(200)
    handler.send_header("Content-Type", "audio/wav")
    # Heard once and dropped (plan D8): nothing may keep a copy.
    handler.send_header("Cache-Control", "no-store")
    handler.send_header("Content-Length", str(len(audio)))
    handler.end_headers()
    handler.wfile.write(audio)
    return True


def _job(handler, verb):
    svc = localvoice.service()
    if verb == "cancel":
        svc.jobs.cancel()
        ok, problem = True, ""
    elif verb == "remove":
        ok, problem = svc.jobs.remove()
    else:
        ok, problem = (svc.jobs.start_install if verb == "install" else svc.jobs.start_download)()
    send_json_response(handler, _status(handler, {"ok": ok, "problem": problem}),
                       status=200 if ok else 409)
    return True


def handle_post(handler, path) -> bool:
    if path == PREFIX + "/speak":
        return _speak(handler)
    if path == PREFIX + "/played":
        read_json_body(handler)
        localvoice.service().folder.mark_played(_device(handler))
        send_json_response(handler, _status(handler))
        return True
    verb = _JOB_ROUTES.get(path)
    if verb:
        return _job(handler, verb)
    return False
