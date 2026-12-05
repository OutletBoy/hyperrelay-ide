"""phonemode -- the switch in the IDE that puts the IDE on the phone.

``phoneaccess`` answers "which interfaces does the IDE bind, and what key guards
the exposed one". It decides that at the double-click, and the only way to change
the answer is to close one launcher window and open another.

This module is the other door: **a switch inside the running IDE**. OFF is the
default and is exactly today's local-only IDE. ON opens a SECOND listener on
every interface IN THE SAME PROCESS, with a freshly armed ``PhoneAccessGate`` on
it; OFF closes that listener and forgets the key. The loopback listener the IDE
was started on is never touched, so the person at the PC keeps working either
way and nothing restarts.

WHY A SECOND LISTENER AND NOT A REBIND
--------------------------------------
Rebinding means closing the socket the IDE is being used through and opening
another, which drops every in-flight request -- the IDE would flicker on the
machine running it every time the switch moved. Two listeners over one handler
class cost one socket and one thread, and the gate is per-listener, which is the
property that matters: the loopback door stays ungated and the wifi door is
gated, at the same instant, with no branch anywhere downstream.

THE ONE RULE THIS MODULE EXISTS TO KEEP
---------------------------------------
**A switch that says OFF is off.** Everything else here is recoverable; a person
who believes phone mode is off while the door is open has been actively misled
by the thing that was supposed to protect them, and they will never find out on
their own. So ``turn_off`` does not set a flag: it calls ``shutdown()`` on the
second server and then ``server_close()`` on its listening socket, and it drops
the gate, so nothing on the wifi answers at all (``tests/test_phonemode.py``: a
real socket, a one-second budget). OFF does not sign the phone out (tsguide-2
D5, by ruling): with the listener closed there is nothing reachable to protect.

OFF CLOSES THE DOOR; **RESET KEY** CHANGES THE LOCK. THEY ARE NOT THE SAME ACT
------------------------------------------------------------------------------
Until 2026-09-16 they were: ``turn_on`` minted a brand-new key, so every flick
of the switch invalidated the phone that had already been set up. That was never
a decision -- it was a side effect of the key being born in the gate's
constructor -- and it is the same defect as the key dying at a restart, wearing
different clothes. Both are gone.

The key now comes from ``server/phonekey.py`` and is the same across restarts
AND across the switch, so **the person scans once, bookmarks it, and it keeps
working.** Revoking it is a deliberate act with its own button: ``reset_key``
mints a new key, stores it, and re-arms the live gate in place, so the OLD key
is refused on the very next request without the listener moving. The phone's
saved sign-in comes from the key (D5), so Reset key revokes it with the bookmark.

TWO DOORS, ONE STATE
--------------------
When the process was started by the exposed launcher, the FIRST listener is
already on every interface with the gate armed. There is nothing for this module
to open and nothing it may close -- closing it would take the IDE away from the
window that is running it. So it reports ON, reports that the launcher holds it,
and refuses ``turn_off`` with the sentence that says which window to close.

WHERE TAILSCALE DETECTION LIVES
-------------------------------
Next door, in ``server/phonemode_tailscale.py``. This file owns the SWITCH; that
one answers "can this PC be reached from away", and it is the only part of the
feature that shells out. Only ``detect_tailscale`` and ``TAILSCALE_ABSENT`` are
imported back here, and **a test substituting the resolver or the runner patches
them THERE, never on this module** -- a patch aimed here lands on a re-exported
name nothing reads, and passes while measuring nothing.
"""

from __future__ import annotations

import http.server
import socketserver
import threading
import time
import xml.sax.saxutils

from server.phoneaccess import PhoneAccessGate, lan_ip
from server.phonepresence import record_for, remember_own_addresses, seen_for
from server.phonedash import DashboardDoor
from server.phonekey import PhoneKeyStore
from server.phonelink import NOT_LINKED, link_for, remember_own_name
from server.phonemode_tailscale import TAILSCALE_ABSENT, detect_tailscale

# --------------------------------------------------------------- constants

#: The second listener faces every interface. It is the whole point of the
#: switch, and ``PhoneAccessGate`` arms itself on exactly this value.
EXPOSED_HOST = "0.0.0.0"

#: ``serve_forever``'s poll interval, and therefore the upper bound on how long
#: ``shutdown()`` takes to return. The contract the panel makes with the person
#: is "off within a second"; CPython's 0.5s default spends half that budget on
#: one poll, so it is set here rather than inherited.
SHUTDOWN_POLL_SEC = 0.05

#: How long ``turn_off`` waits for the serving thread to actually end. Past it
#: the socket is already closed -- the door is shut either way -- so this is a
#: hygiene bound, not the safety one.
THREAD_JOIN_SEC = 3.0

#: How the code is drawn. The border is the quiet zone every scanner needs to
#: find the code at all; four modules is the standard and two is the working
#: floor for a code read off a bright screen at arm's length.
QR_BOX_SIZE = 8
QR_BORDER = 3


# ------------------------------------------------------------ what it says

#: EVERY string this slice puts in front of a person, in one place.
#:
#: They live in Python rather than in the components that render them because
#: they are RULED (ADR-111) and because one place is the only way a
#: forbidden-words test can cover all of them at once: the panel and the chip
#: render from this dict, served over ``/api/phonemode``, so the test that reads
#: it reads what the person sees. The two off-page lines are the exception --
#: the page renders when the server is gone, so the phone's copy of them is in
#: the component, and ``test_phonemode.py`` pins it verbatim against these.
#:
#: The bar these are written to: the reader has never heard the words "bind",
#: "token" or "tailnet". If a line needs a sentence of explanation from an
#: engineer, the line has failed, however correct the code under it is.
UI_TEXT = {
    # the toolbar
    "toolbar_label": "Phone mode",
    "toolbar_hint": "Use HyperRelay from your phone.",
    "busy_label": "Working...",
    # the panel, top
    "panel_title": "Phone mode is on.",
    "panel_title_off": "Phone mode is off.",
    "panel_warning": (
        "Anyone on your wifi can use your IDE, your keys and your files while "
        "this is on. Turn it off when you are done."
    ),
    # Section 1 lists three things the switch does not do and rules that the
    # panel says THE LAST of them in one line. That one -- nothing is reachable
    # from the open internet -- is the line, restored here in the ruled words.
    # The router clause stays beside it: it is the question a person asks next
    # and the answer is no.
    "panel_reach": (
        "This does not make anything reachable from the open internet, and it "
        "does not change your router."
    ),
    # the wifi half
    "wifi_heading": "On your wifi",
    "wifi_hint": "Point your phone's camera here.",
    "type_it_label": "or type:",
    "copy_label": "Copy",
    "copied_label": "Copied",
    "copy_failed_label": "Could not copy -- select the line and copy it by hand.",
    # the loop half -- the THIRD code, added by slice phonemode-dash. It is
    # shown only when the loop door actually opened; when it did not, the
    # panel shows the sentence from ``server/phonedash.py`` INSTEAD, never a
    # code beside an excuse (a dead code somebody scans and gets nothing from
    # is worse than no code).
    "loop_heading": "Your loop",
    "loop_hint": "The same loop page you use on this PC.",
    # What the SECOND door exposes, which the panel warning above does not
    # cover: that one is about the IDE, the keys and the files. This one names
    # the loop's own contents, because they are a different thing to lose and
    # the person is being asked to accept both at once.
    "loop_reach": (
        "Anyone on your wifi who has this code can also read your loop's "
        "messages and notes."
    ),
    # the from-anywhere half
    "anywhere_heading": "From anywhere",
    # >>> WHEN TAILSCALE IS READY THESE THREE LEAD THE PANEL AND THE WIFI CODE
    # GOES UNDER A FOLD. The insight that drives the whole shape: a Tailscale
    # address reaches this PC ON THE HOME WIFI TOO. So a person who has set it
    # up never needs the wifi code again -- and showing them two codes invites
    # them to bookmark the one that only works in one place. <<<
    #
    # The branch is on READY, never on installed: a code that cannot work is
    # worse to lead with than the wifi code.
    "anywhere_lead_heading": "Your phone, anywhere",
    "anywhere_lead_hint": "Works at home and away. Bookmark it once.",
    # The phone's side of it, said ONCE and only here.
    "anywhere_app_note": "Keep the Tailscale app switched on on your phone.",
    # The fold the wifi code moves under. It is a question rather than a label
    # because the person who needs what is inside it is the person who would
    # answer yes.
    "wifi_fold_label": "No Tailscale on this phone?",
    "anywhere_signed_out": (
        "Tailscale is installed but not signed in. Open it and sign in, then "
        "come back here."
    ),
    # ONE sentence of what Tailscale is, and no more. Shown only where the
    # three setup steps are -- to somebody who has not got it yet and has to
    # decide whether to. The subject is named so the fragment is a sentence.
    "tailscale_what_it_is": (
        "Tailscale is a free app that lets your own devices reach each other "
        "from anywhere, privately."
    ),
    "setup_heading": "Set up once, about five minutes:",
    "setup_step_1": "Install Tailscale on this PC and sign in.",
    "setup_step_2": "Install it on your phone and sign in with the same account.",
    "setup_step_3": "Come back here -- this box fills in by itself.",
    "setup_link_label": "Get Tailscale",
    "setup_link_url": "https://tailscale.com/download",
    # the buttons
    "turn_on_label": "Turn phone mode on",
    "turn_off_label": "Turn phone mode off",
    "close_label": "Close",
    # changing the lock while the door stays open. Offered only while phone
    # mode is ON -- see ``PhoneMode.reset_key`` for why, and why the OFF panel
    # does not grow a fourth thing.
    "reset_key_label": "Make a new key",
    # It asks once first (qrstep D4): a new key breaks the phone's bookmark and
    # signs it out, and the Tailscale guide's copy of this button asks the same
    # question in these same words (settings-tailscale-link.js WORDS, pinned by
    # tests/settings_redesign/test_qrstep_one_step.js).
    "reset_key_ask": (
        "Make a new key? The address and the code change, so your old bookmark "
        "and your phone's sign-in stop working until you scan the new code."
    ),
    "reset_key_confirm_label": "Yes, make a new key",
    "reset_key_cancel_label": "Cancel",
    #: The completion surface for it (universal-ui-spec-completeness section 4).
    #: The code on screen changes, which is a change almost nobody perceives, so
    #: the panel says what happened and what to do about it. NOT ruled in the
    #: plan -- added here because a write with no confirmation is an unfinished
    #: write, and it says the consequence rather than "Done".
    "reset_key_done": "New key made. Scan the new code on your phone and replace your bookmark.",
    # the chip, which cannot be hidden while phone mode is on
    "chip_text": "Phone mode on -- anyone on your wifi can use this.",
    # What the chip says once the anywhere door is open. RULED by the LA in the
    # slice plan and used verbatim. NOTE, because it is not obvious from the
    # words: the wifi door is the SAME listener and is still open, so the
    # panel's own warning -- which is unchanged -- is where that half is said.
    "chip_text_anywhere": "Phone mode on -- your devices, anywhere",
    "chip_off_label": "Off",
    # Asked on the phone before Off, because Off closes the door the phone is
    # using (phoneparity D2: a change that would cut this phone off asks first
    # and says so). Not asked at the PC, where Off takes nothing away.
    "turn_off_from_phone_ask": (
        "Turn phone mode off? This phone will lose the IDE until phone mode is "
        "turned back on at the PC."
    ),
    # The ask is inline, in the IDE's own style, like Make a new key's
    # (SUPERVISOR ruling 2026-09-23 on phoneparity concern 1): focus lands on
    # Cancel, because a Yes cannot be undone from the phone.
    "turn_off_from_phone_confirm_label": "Yes, turn it off",
    "turn_off_from_phone_cancel_label": "Cancel",
    # the page the phone gets when the switch is turned off under it. These
    # three are the ONLY strings the phone renders without asking the server
    # for them -- it cannot ask, because by then the server is not there --
    # so the component carries its own copy and a test pins it to these.
    "off_page_title": "Phone mode was turned off on the PC.",
    "off_page_body": (
        "This IDE is not on your wifi any more. Turn phone mode back on at the "
        "PC to use it from here again."
    ),
    "off_page_retry": "Check again",
    # the code itself
    "qr_alt": "A code to point your phone's camera at.",
    "qr_missing": (
        "The code could not be drawn on this PC. The line under it still works "
        "-- type it into the phone."
    ),
}

#: The launcher holds the door open; the panel may not pretend otherwise.
LOCKED_NOTE = (
    "Phone mode was started by the launcher window. Close that window to turn "
    "it off."
)

#: Section 6's first edge case, in one line, and never a stack trace.
ADDRESS_TAKEN = (
    "Another program on this PC is already using the address the IDE needs, so "
    "phone mode could not start. Close that program and try again."
)

#: Anything else the operating system says when the listener will not open. The
#: reason is deliberately NOT echoed: it is an OS string in OS words, and the
#: action the person can take is the same one either way.
COULD_NOT_START = (
    "Phone mode could not start on this PC. Nothing changed -- the IDE is still "
    "on this machine only."
)


#: The refusals this slice's routes speak. They are here rather than in the
#: route module for one reason: the forbidden-words sweep reads THIS module, and
#: an error message is a string a person reads (dispatch: "panel, chip, OFF
#: page, tooltips, errors").
#: Being on this PC is not being this IDE. A page open in the browser here
#: reaches the routes from 127.0.0.1 just as the IDE's own page does, so the
#: switch says no to a press that a browser says came from another page.
NOT_FROM_THIS_PAGE = (
    "Phone mode is switched by the IDE itself, not by another page open in "
    "this browser."
)
NOTHING_TO_SHOW = (
    "Phone mode is off, so there is no code to show."
)
#: "Reset key" is only offered while phone mode is ON, so this is the answer to
#: a caller that pressed it anyway -- a stale panel, or anything that is not the
#: panel. It is a plain fact rather than a scolding: while the switch is off the
#: key opens nothing at all, because there is no second listener and the
#: loopback one is not gated, so there is nothing to revoke.
NOTHING_TO_RESET = (
    "Phone mode is off, so there is no key to reset."
)

#: The codes the panel can ask for. A ``which`` outside this set is not a
#: code that exists, and the route says so rather than guessing "wifi".
#:
#: ``loop`` is the loop dashboard (slice phonemode-dash). It is listed here and
#: nowhere else: ``server/routes/phonemode.py`` reads THIS tuple, so the route
#: needed no edit to learn the third code -- which is the property that stops
#: the set of codes and the set of codes the route will serve drifting apart.
QR_KINDS = ("wifi", "anywhere", "loop")


# --------------------------------------------------------------- the code


def qr_svg(url):
    """``url`` drawn as a scannable SVG, or None when it cannot be drawn.

    **The code carries the key.** That is the whole point of it: the key is a
    long random string, nobody types one into a phone correctly, so the camera
    types it instead. Every rule about where this may be rendered
    (``server/routes/phonemode.py``: only while ON, and only to a request from
    this machine) follows from that one fact.

    The URL is also written into the picture's own ``<desc>``. That is not
    decoration: it is what lets a test assert the picture served is a picture
    of THIS url without decoding a bitmap, and it discloses nothing, because
    anything that can fetch the picture can already scan it.

    None rather than an exception when the drawing library is missing or
    unhappy: the panel has a line for that case, and the typed URL underneath
    still gets the person onto the phone.
    """
    try:
        import qrcode
        import qrcode.image.svg
    except Exception:                            # noqa: BLE001 - see docstring
        return None
    try:
        code = qrcode.QRCode(box_size=QR_BOX_SIZE, border=QR_BORDER)
        code.add_data(url)
        code.make(fit=True)
        drawn = code.make_image(image_factory=qrcode.image.svg.SvgPathImage)
        markup = drawn.to_string(encoding="unicode")
    except Exception:                            # noqa: BLE001 - see docstring
        return None
    head, tag_end, tail = markup.partition(">")
    if not tag_end:
        return markup
    return head + tag_end + ("<desc>%s</desc>" % xml.sax.saxutils.escape(url)) + tail


# ---------------------------------------------------------------- the switch


class PhoneMode:
    """The switch, its second listener, and everything the panel reads.

    ``handler_cls`` is the production request handler -- the one the IDE's own
    listener already uses. The second listener serves the SAME class through a
    subclass that carries its own armed gate, so every route, every asset and
    every future verb reaches the phone identically to the way it reaches the
    PC, with the gate as the only difference. A separate handler for the phone
    would be a second IDE to keep in step, and it would rot.
    """

    def __init__(self, handler_cls, port=8080, launcher_gate=None,
                 detect=detect_tailscale, key_store=None,
                 dashboard_door=None, arrivals=None):
        self._handler_cls = handler_cls
        self._port = int(port)
        self._detect = detect or detect_tailscale
        #: Where this PC's key lives between runs. Injectable for one reason
        #: and it is not elegance: the default store is the REAL one on this
        #: machine, and a test that used it would read, overwrite and reset the
        #: key the person running the tests has on their own phone. Both
        #: suites point it at a temporary directory.
        self._keys = key_store if key_store is not None else PhoneKeyStore()
        self._lock = threading.RLock()
        self._server = None
        self._thread = None
        self._gate = None
        self._active_port = None
        #: THE SECOND DOOR. Built here; OPENING it is ``_open_loop_door``,
        #: called by ``turn_on`` and, below, by a launcher-locked start.
        #: Constructing it touches no socket and reads no file, so importing
        #: this module still starts nothing (the property `serverport` landed).
        #: It is handed this module's timing contract and its sentence-picker
        #: rather than keeping copies -- see ``DashboardDoor``.
        self._dash = dashboard_door if dashboard_door is not None else DashboardDoor(
            SHUTDOWN_POLL_SEC, THREAD_JOIN_SEC, _problem_for,
        )
        #: Why the LAST attempt to open the loop door failed, in the words the
        #: panel prints. Empty when it opened, and empty when phone mode is
        #: off. It is stored rather than recomputed because the reason is a
        #: fact about a bind that already happened, and asking again later
        #: could answer differently while showing the person a stale code.
        self._dash_problem = ""
        #: A DISARMED launcher gate is a loopback start, which is the normal
        #: case and not a lock at all -- so the gate's own ``armed`` decides,
        #: never the caller's word for it.
        armed = launcher_gate is not None and getattr(launcher_gate, "armed", False)
        self.locked_by_launcher = bool(armed)
        self._arrivals = record_for(arrivals, launcher_gate if armed else None)
        if self.locked_by_launcher:
            self._gate = launcher_gate
            self._active_port = self._port
            #: THE FIX (2026-09-16): a launcher-locked start now opens the
            #: loop door on the same call the switch makes below, instead of
            #: setting the gate and stopping. Before this, ``loop_url`` and
            #: ``loop_problem`` were both blank whenever the launcher held the
            #: switch -- the panel said nothing at all about a door nobody
            #: tried, which is the worst of the three states ``state()``
            #: distinguishes.
            self._open_loop_door(launcher_gate)

    # ------------------------------------------------------------- writing

    def adopt_bound_port(self, port):
        """Take the port the IDE REALLY bound, which is not always the one asked for.

        This object is built while the IDE is still starting, out of the port on
        the command line -- and ``--port 0`` is not a port at all, it is "any
        free one, you pick". The launcher hands the real number over the moment
        its socket exists, so the address this switch prints at the person
        holding the phone is one that answers.

        The switch's OWN listener, when it is running, owns ``_active_port``
        and is left alone: that port came off its own socket and is already the
        truth.
        """
        with self._lock:
            self._port = int(port)
            if self.locked_by_launcher and self._server is None:
                self._active_port = self._port

    # ------------------------------------------------------------- reading

    @property
    def is_on(self):
        return self.locked_by_launcher or self._server is not None

    @property
    def port(self):
        """The port the phone reaches, or None when the switch is off."""
        return self._active_port

    @property
    def key(self):
        return self._gate.token if self._gate is not None else None

    @property
    def session(self):
        return self._gate.session if self._gate is not None else None

    @property
    def gate(self):
        """The armed gate while ON, else None -- for this PC's own addresses."""
        return self._gate

    # ------------------------------------------------------------ flipping

    def _open_loop_door(self, gate):
        """Open the loop door on ``gate`` and record why, if it did not.

        ONE CALL, used by both places that arm a gate: a launcher-locked
        start (``__init__``, above) and the switch (``turn_on``, below). Two
        copies of this sequence would drift, and the one that drifted is the
        one nobody is looking at -- which is exactly how the launcher path
        went a whole slice without ever calling it at all.
        """
        opened = self._dash.open(gate)
        self._dash_problem = "" if opened.get("ok") else (
            opened.get("problem") or "")

    def turn_on(self):
        """Open the second listener. Idempotent; never raises."""
        with self._lock:
            if self.is_on:
                return {"ok": True, "problem": ""}
            #: The SAME key across the switch and restarts: a bookmark or saved sign-in works.
            gate = PhoneAccessGate(EXPOSED_HOST, key_store=self._keys, arrivals=self._arrivals)
            try:
                server = self._build_server(gate)
            except OSError as err:
                return {"ok": False, "problem": _problem_for(err)}
            except Exception:                    # noqa: BLE001 - never a trace
                return {"ok": False, "problem": COULD_NOT_START}
            thread = threading.Thread(
                target=server.serve_forever,
                kwargs={"poll_interval": SHUTDOWN_POLL_SEC},
                daemon=True,
                name="phonemode-listener",
            )
            thread.start()
            self._server = server
            self._thread = thread
            self._gate = gate
            self._active_port = server.server_address[1]
            #: THE SECOND DOOR, on the SAME gate object -- not a copy of the
            #: key, the same lock. That is what makes ``reset_key`` revoke both
            #: with no code of its own, and it is why this line passes ``gate``
            #: rather than ``gate.token``.
            #:
            #: A failure here is NOT a failure of the switch, and is
            #: deliberately not returned as one: the IDE door above is already
            #: open and the phone can already reach the IDE. Saying "phone mode
            #: could not start" at this point would be false, and would invite
            #: the person to press the switch again to fix a door that is
            #: already working.
            self._open_loop_door(gate)
            return {"ok": True, "problem": ""}

    def turn_off(self):
        """Close the second listener and forget the key. Idempotent.

        The order is deliberate. ``shutdown()`` comes before ``server_close()``
        because closing the listening socket out from under a running
        ``serve_forever`` leaves its selector polling a closed handle -- which
        on this platform raises inside the serving thread and leaves
        ``shutdown()`` waiting for a loop that has already died. Shut the loop
        down first, then close the socket; both are inside the one-second
        budget with ``SHUTDOWN_POLL_SEC`` where it is.
        """
        with self._lock:
            if self.locked_by_launcher:
                return {"ok": False, "problem": LOCKED_NOTE}
            #: BOTH doors, and the loop one FIRST. The switch's promise is
            #: "off is off", and the door that is closed last is the one that
            #: is open longest -- so the one a person is least likely to be
            #: watching goes first, and the IDE door, whose closure they can
            #: see on the phone in their hand, goes last.
            #:
            #: Closed unconditionally, including when it was never opened:
            #: ``close`` is idempotent, and a branch here would be a branch
            #: that could be wrong about whether a door is open.
            self._dash.close()
            self._dash_problem = ""
            server, thread = self._server, self._thread
            self._server = self._thread = None
            self._gate = None
            self._active_port = None
            if server is None:
                return {"ok": True, "problem": ""}
            try:
                server.shutdown()
                server.server_close()
            except Exception:                    # noqa: BLE001 - never a trace
                pass
            if thread is not None:
                thread.join(timeout=THREAD_JOIN_SEC)
            return {"ok": True, "problem": ""}

    def reset_key(self):
        """Change the lock. The OLD key is refused from the next request on.

        ADR-126, both polarities, and the second one is the one that matters: a
        reset that merely made a NEW key appear would look identical on screen
        to a reset that did nothing at all, and the person who pressed it
        because the key had leaked would be worse off than before -- they would
        believe they had closed something. So this is measured in
        ``tests/test_phonemode.py`` by a test that fails if the old key still
        opens the door AND by one that fails if the new one does not.

        IT IS OFFERED ONLY WHILE PHONE MODE IS ON, and the reason is not
        tidiness. While the switch is off there is no second listener and the
        loopback one is not gated, so the key opens nothing whatever: a reset
        there would be a control with no effect, dressed as a safety action.
        The OFF panel is also ruled to be exactly three things -- the warning,
        the reach, and one big button -- and a fourth control there is one more
        line to read past on the way to the only decision that panel exists to
        put in front of somebody.

        A LAUNCHER-HELD start CAN reset, unlike ``turn_off``, which refuses.
        The two are different acts: turning off would close the listener the
        launcher window is running the IDE on, and take the IDE away from the
        window that opened it; changing the key touches nothing but two
        strings, and the launcher's own repeating reminder reprints the live
        key within the next few minutes. Refusing here would leave somebody who
        started from the launcher with no way to revoke a leaked key at all
        except closing the window, which is the thing they were told they no
        longer had to do.
        """
        with self._lock:
            if not self.is_on or self._gate is None:
                return {"ok": False, "problem": NOTHING_TO_RESET}
            self._gate.rearm(self._keys.mint())
            return {"ok": True, "problem": ""}

    def _build_server(self, gate):
        base = self._handler_cls

        class _PhoneModeServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
            daemon_threads = True
            #: Same listen backlog as the main server (server.py) and for the
            #: same measured reason: a phone page load is the same burst.
            request_queue_size = 128
            #: Explicitly OFF, and it is a safety property rather than a style
            #: choice. On Windows ``SO_REUSEADDR`` lets a second socket bind a
            #: port another program is ALREADY holding; with it on, the switch
            #: would report ON while the phone reached the other program. The
            #: bind has to fail so the panel can say so (``ADDRESS_TAKEN``).
            allow_reuse_address = False

        handler = type(
            "PhoneModeHandler", (base,), {"phoneaccess_gate": gate},
        )
        return _PhoneModeServer((EXPOSED_HOST, self._port), handler)

    # -------------------------------------------------------- what it says

    def loop_url(self):
        """The loop dashboard's URL for the phone, or "" when that door is shut.

        Built by ``PhoneAccessGate.phone_url`` with the page's path, NOT by
        formatting a URL here: one key, two doors, and exactly one piece of
        code that knows how to put a key into an address.

        It answers "" rather than a guess whenever the door is not actually
        open, which is the rule the whole third code follows -- an address for
        a door that did not open is the dead code the plan forbids.
        """
        if not self.is_on or self._gate is None:
            return ""
        if not self._dash.is_open or self._dash.port is None:
            return ""
        return self._gate.phone_url(self._dash.port, self._dash.page_path()) or ""

    def urls(self):
        """``(wifi_url, anywhere_url, tailscale)`` for the panel, or blanks.

        Both URLs carry the key, so this is only ever reached through
        ``state(loopback=True)``.
        """
        if not self.is_on or self._gate is None:
            return "", "", dict(TAILSCALE_ABSENT)
        port = self._active_port or self._port
        wifi = self._gate.phone_url(port) or ""
        tailscale = self._detect()
        remember_own_addresses(self._gate, tailscale.get("address"))   # this PC, never a phone
        anywhere = ""
        #: Decision 4: the NAME when there is one. A Tailscale address can
        #: change when the account is signed out and back in; the name survives
        #: it, and a code that stops working after a re-login is a code the
        #: person cannot tell from a broken one.
        target = tailscale.get("name") or tailscale.get("address")
        if tailscale.get("ready") and target:
            anywhere = "http://%s:%d/?k=%s" % (target, port, self._gate.token)
            remember_own_name(self._gate, target)   # phonelink D4: this PC's current name
        return wifi, anywhere, tailscale

    def state(self, loopback):
        """Everything the panel renders.

        Every route passes ``loopback=True`` for every caller it admits, the
        phone included (phoneparity D2: a phone that got in showed the key the
        URLs carry). ``loopback=False`` blanks the URLs and the times; no route
        asks for it, and ``tests/test_phoneparity.py`` fails if one starts to.
        """
        state = {
            "on": self.is_on,
            "locked_by_launcher": self.locked_by_launcher,
            "locked_note": LOCKED_NOTE if self.locked_by_launcher else "",
            "text": dict(UI_TEXT),
            "wifi_url": "",
            "anywhere_url": "",
            #: The third code, and the sentence that REPLACES it. Exactly one
            #: of these two is ever non-empty: a url when the loop door
            #: opened, a sentence when an attempt to open it failed, and BOTH
            #: empty only when phone mode itself is off, so no attempt was
            #: ever made. A launcher-locked start attempts it too, on the same
            #: call the switch makes -- see ``_open_loop_door``.
            #: Both empty means the panel says nothing at all about the loop,
            #: which is the only honest thing to say when nothing was tried.
            "loop_url": "",
            "loop_problem": "",
            "tailscale": dict(TAILSCALE_ABSENT),
        }
        state["phone_seen"] = seen_for(self._arrivals, loopback)   # the times (tsguide-2, phonelink)
        state["phone_link"] = dict(NOT_LINKED)                     # step 5's facts (phonelink)
        if not loopback:
            return state
        if self.is_on:
            wifi, anywhere, tailscale = self.urls()
            state["wifi_url"] = wifi
            state["anywhere_url"] = anywhere
            state["loop_url"] = self.loop_url()
            state["loop_problem"] = "" if state["loop_url"] else self._dash_problem
            state["tailscale"] = tailscale
            state["phone_link"] = link_for(self._keys, self._gate, state["phone_seen"],
                                           anywhere, int(time.time() * 1000))
        else:
            state["tailscale"] = self._detect()
        return state

    def qr_for(self, which):
        """The picture for ``which`` (``"wifi"`` or ``"anywhere"``), or None.

        None means there is nothing to draw: the switch is off, or the
        "from anywhere" address does not exist on this PC yet. The route turns
        that into the right refusal; this never guesses one, and it never
        quietly substitutes the other code -- a person who asked for the code
        that works away from home must not be handed the one that only works
        in the house.
        """
        if not self.is_on:
            return None
        wifi, anywhere, _ = self.urls()
        url = {"wifi": wifi, "anywhere": anywhere,
               "loop": self.loop_url()}.get(which, "")
        if not url:
            return None
        return qr_svg(url)


def _problem_for(err, taken=ADDRESS_TAKEN, other=COULD_NOT_START):
    """The plain sentence for an OS refusal to open a listener.

    The two sentences are parameters because there are now TWO doors and they
    fail into different words: the IDE door failing means phone mode did not
    start, while the loop door failing means one of two codes is missing and
    the IDE is still on the phone. What does NOT differ is the CLASSIFICATION
    -- which OS refusals mean "something already answers there" -- so that part
    is written once, here, and both doors ask this function rather than each
    keeping its own list of error numbers to get out of step.
    """
    if getattr(err, "errno", None) in _ADDRESS_IN_USE:
        return taken
    #: WinError 10013 is the OTHER way Windows says "that address is taken",
    #: and it is matched on ``winerror`` rather than ``errno`` deliberately:
    #: its errno is 13, which on POSIX is an ordinary EACCES -- what a bind to
    #: a privileged port gives an unprivileged process -- and answering "another
    #: program is already using it" to THAT would be a confident wrong sentence.
    #: ``winerror`` exists only on Windows, so this cannot fire there.
    #:
    #: MEASURED 2026-09-16 on this machine: binding a held port refuses with
    #: 10048 when the socket does not ask to re-use, and with 10013 when it
    #: does and the holder never opted in. Both are the same fact to a person.
    if getattr(err, "winerror", None) == _WSAEACCES:
        return taken
    if "in use" in str(err).lower() or "normally permitted" in str(err).lower():
        return taken
    return other


#: ``EADDRINUSE`` everywhere, plus the WinSock number Windows raises instead.
#: ADR-072: this set is not the enforcer -- ``_problem_for`` falls back to the
#: winerror test, then the string test, then to ``COULD_NOT_START``, so a number
#: missing from here still produces a sentence and never a trace.
_ADDRESS_IN_USE = frozenset({98, 48, 10048})

#: WinSock ``WSAEACCES``. Matched on ``winerror`` only -- see ``_problem_for``.
_WSAEACCES = 10013


def wifi_address():
    """This machine's address on the wifi, or None. One import for callers."""
    return lan_ip()
