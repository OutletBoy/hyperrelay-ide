"""phonedash -- the SECOND door the phone-mode switch opens: the loop dashboard.

ONE REASON TO CHANGE: how the loop's dashboard is put on the wifi.

``phonemode`` owns the switch and the first door (the IDE itself). This module
owns the second one, and it exists as its own file for a reason that is not
tidiness: the IDE must not depend on the loop's tooling being present. The loop
lives under ``tools/cc-relay/`` and is developer equipment; the IDE ships
without it perfectly well. So every reference to it in this file is LAZY and
GUARDED, and a PC with no loop on it gets a plain sentence and no second door,
never an import error at start-up.

ONE SWITCH, ONE KEY, TWO DOORS
------------------------------
The two doors share the SAME ``PhoneAccessGate`` OBJECT -- not the same key
copied into two places, the same object. That is the whole design, and the
property it buys is the one that was asked for: **"Reset key" revokes both
doors at once, with no code in this module at all**, because there is one lock
and ``PhoneAccessGate.rearm`` mutates it in place. A second gate, or a copy of
the key, would need a second revocation path, and the day the two drifted apart
the person would press Reset key and be told the lock had changed while one of
their two doors still opened on the old one.

The gate is applied by the dashboard's OWN module
(``tools/cc-relay/lib/serve_http.py``), through the same ``PhoneAccessMixin``
that gates the IDE. There is no second implementation of the rule here, and
this file deliberately contains no authorisation logic whatsoever -- if you are
reading it looking for the check, it is not here, and that is the point.

WHAT THIS DOOR EXPOSES, AUDITED BEFORE IT WAS OPENED
----------------------------------------------------
The dashboard server was written for a loopback audience and says so in its own
docstring ("LOOPBACK ONLY"). Opening this door is precisely the act that stops
that being true, so its read surface was measured rather than assumed:

  * It serves a WHOLE DIRECTORY (the relay runtime dir) with
    ``SimpleHTTPRequestHandler``, not just the dashboard page. On this machine
    that directory held 5,623 files when this was written, including the seat
    mailboxes, the event log and the loop's notes.
  * Its page token is NOT a second lock on that surface. The token is embedded
    in the page's own bytes, so anything that can read the page can read the
    token; it guards the one write route against a caller that never loaded
    the page, and it was never a read boundary. The KEY is the only thing
    between a phone and that directory.

Both facts are reported rather than absorbed, and two things were changed in
consequence, both on the exposed door only (see ``build_server``): every
request is gated, including the static reads, and directory indexes are no
longer rendered, so the key does not also buy a browsable map.

WHY THE PORT CAN BE HELD AND THE DOOR STILL "OPENS"
---------------------------------------------------
MEASURED on this machine, 2026-09-16: a wildcard bind SUCCEEDS on a port that
loopback already holds, and with ``SO_REUSEADDR`` on -- which is stock
``ThreadingHTTPServer`` -- a second wildcard bind on a held port succeeds too,
silently. ``build_server`` turns reuse off for this door so that a genuinely
taken port REFUSES (errno 10048) and this module can say so. The loopback
overlap is left alone and is correct: the loop's own ``relay.py serve`` keeps
answering on 127.0.0.1 and this door answers on the wifi address, which is the
only address the phone ever uses.
"""

from __future__ import annotations

import sys
import threading
from pathlib import Path

#: Where the loop lives inside this repo, and the file that proves it is set
#: up. Relative to the project root, which is this file's grandparent.
LOOP_DIR = ("tools", "cc-relay")
LOOP_CONFIG = "ccrelay.config.json"

#: The dashboard's own page and its home port. The page name is the one
#: ``serve_http`` rewrites the token into; the port is the one the loop's own
#: ``serve`` uses, so a person who knows the dashboard's address at the PC sees
#: the same number on the phone.
DASH_PAGE = "dashboard.html"
DASH_PORT = 8099

#: This door faces every interface. Same value and same reason as the IDE
#: door: it is the entire point of the switch.
EXPOSED_HOST = "0.0.0.0"


# ------------------------------------------------------------ what it says

#: The door's own plain sentences. They live here, beside the only code that
#: can produce them, and the forbidden-words sweep in
#: ``tests/test_phoneaccess_bind.py`` reads them from here by name -- so they
#: are held to the same bar as every other string the switch shows: the reader
#: has never heard the words "bind", "token" or "port".

#: This PC has no loop on it at all. Not a failure -- most PCs running the IDE
#: will never have one -- so it is said as a fact, with no action attached,
#: because there is no action the person should take.
NO_LOOP_HERE = (
    "There is no loop on this PC, so there is nothing to show here."
)

#: The loop is here but has never drawn its page. The plan's edge case: a dead
#: code somebody scans and gets nothing from is worse than no code, so the
#: panel shows this sentence INSTEAD of a code, never beside one.
NO_LOOP_PAGE = (
    "Your loop has not made its page on this PC yet, so there is nothing to "
    "show from your phone."
)

#: Something else on this PC already answers where the loop's page would.
LOOP_ADDRESS_TAKEN = (
    "Another program on this PC is already using the address your loop needs, "
    "so it did not open. The IDE is still on your phone."
)

#: Anything else. The IDE door is already open by the time this is reached, so
#: the sentence says what the person DOES still have rather than only what
#: failed -- one door not opening is not the switch failing.
LOOP_COULD_NOT_OPEN = (
    "Your loop could not be opened on this PC. The IDE is still on your phone."
)


class DashboardDoor:
    """The loop dashboard's listener on the wifi. Closed until ``open``.

    ``poll_sec``, ``join_sec`` and ``problem_for`` are handed IN by
    ``server/phonemode.py`` rather than defined here, and that is not
    ceremony. The one-second OFF contract and the sentence a refused bind
    turns into are the SWITCH's promises, made once in the switch's own
    module; a second copy of either number or either sentence in this file
    would be a second place for the promise to drift, and the copy that drifted
    would be the one nobody re-read. This file holds the door, not the
    contract.
    """

    def __init__(self, poll_sec, join_sec, problem_for,
                 port=DASH_PORT, project_root=None):
        self._poll_sec = poll_sec
        self._join_sec = join_sec
        self._problem_for = problem_for
        self._port = int(port)
        self._root = Path(project_root) if project_root else _project_root()
        self._lock = threading.RLock()
        self._server = None
        self._thread = None
        self._active_port = None

    # ------------------------------------------------------------- reading

    @property
    def is_open(self):
        return self._server is not None

    @property
    def port(self):
        """The port the phone reaches, or None while the door is shut."""
        return self._active_port

    def page_path(self):
        """The dashboard page's path, for the URL the phone is given.

        A path and not a bare "/": the exposed door no longer renders
        directory indexes, so "/" is a 404 there. The person must be handed the
        address of the PAGE.
        """
        return "/" + DASH_PAGE

    # ------------------------------------------------------------ flipping

    def open(self, gate):
        """Open the door with ``gate`` -- the SAME object the IDE door uses.

        Returns ``{"ok": bool, "problem": str}`` and never raises. Every way
        this can fail is a sentence, because the caller is a switch a person
        just pressed and the panel has one line to put the answer on.

        The IDE door is already open by the time this runs. So a failure here
        is reported and is NOT escalated into a failure of the switch: phone
        mode is on, the IDE is on the phone, and one of the two codes is
        replaced by a sentence saying why it is not there.
        """
        with self._lock:
            if self.is_open:
                return {"ok": True, "problem": ""}
            loop = self._loop_pieces()
            if loop.get("problem"):
                return {"ok": False, "problem": loop["problem"]}
            try:
                server = loop["build"](
                    loop["runtime_dir"], loop["roster_names"],
                    cfg_path=str(loop["config"]),
                    port=self._port, host=EXPOSED_HOST,
                    project_root=str(self._root), gate=gate,
                )
            except OSError as err:
                return {"ok": False, "problem": self._problem_for(
                    err, LOOP_ADDRESS_TAKEN, LOOP_COULD_NOT_OPEN)}
            except Exception:                    # noqa: BLE001 - never a trace
                return {"ok": False, "problem": LOOP_COULD_NOT_OPEN}
            thread = threading.Thread(
                target=server.serve_forever,
                kwargs={"poll_interval": self._poll_sec},
                daemon=True,
                name="phonemode-dashboard",
            )
            thread.start()
            self._server = server
            self._thread = thread
            self._active_port = server.server_address[1]
            return {"ok": True, "problem": ""}

    def close(self):
        """Shut the door. Idempotent, never raises.

        Same order and same reasoning as the IDE door: ``shutdown()`` before
        ``server_close()``, because closing the listening socket under a live
        ``serve_forever`` leaves its selector polling a closed handle.
        """
        with self._lock:
            server, thread = self._server, self._thread
            self._server = self._thread = None
            self._active_port = None
            if server is None:
                return {"ok": True, "problem": ""}
            try:
                server.shutdown()
                server.server_close()
            except Exception:                    # noqa: BLE001 - never a trace
                pass
            if thread is not None:
                thread.join(timeout=self._join_sec)
            return {"ok": True, "problem": ""}

    # ------------------------------------------------- finding the loop

    def _loop_pieces(self):
        """The loop's builder, runtime dir and seat names -- or a sentence.

        EVERY failure in here is "this PC has no usable loop", which is an
        ordinary state and not an error: the import can fail because the loop
        is not installed, the config can be absent, the roster can be missing,
        the page can never have been drawn. The person gets one of two
        sentences and the switch carries on.
        """
        root = self._root
        #: TWO DIFFERENT QUESTIONS, and conflating them was a real bug caught
        #: by the tests in this slice. "Where is the loop's CODE" is a fact
        #: about where THIS file is installed and is never a parameter: the
        #: loop that ships beside the IDE is the only one whose code may be
        #: imported into the IDE's process. "WHICH loop configuration" is a
        #: separate question, and it is ``self._root``, so a caller -- in
        #: practice a test -- can point at another runtime directory without
        #: having to own a second copy of the loop's source to do it.
        code_dir = _project_root().joinpath(*LOOP_DIR)
        config = root.joinpath(*LOOP_DIR, LOOP_CONFIG)
        if not config.is_file():
            return {"problem": NO_LOOP_HERE}
        if str(code_dir) not in sys.path:
            # The loop's own modules import each other as ``lib.x``, so its
            # directory is what goes on the path -- the same thing relay.py
            # does to itself at start-up.
            sys.path.insert(0, str(code_dir))
        try:
            from lib import config as configlib
            from lib import roster as rosterlib
            from lib import serve_http as servelib
        except Exception:                        # noqa: BLE001 - no loop here
            return {"problem": NO_LOOP_HERE}
        try:
            cfg = configlib.load_config(config_path=str(config),
                                        project_root=str(root))
            names = rosterlib.load_roster(cfg).names()
        except SystemExit:
            # startup_config turns a bad config into SystemExit. This is not a
            # process boundary -- it is a switch somebody pressed -- so it is
            # caught and becomes a sentence rather than taking the IDE down.
            return {"problem": NO_LOOP_HERE}
        except Exception:                        # noqa: BLE001 - no loop here
            return {"problem": NO_LOOP_HERE}
        runtime_dir = Path(cfg.runtime_dir)
        if not (runtime_dir / DASH_PAGE).is_file():
            return {"problem": NO_LOOP_PAGE}
        return {
            "problem": "",
            "build": servelib.build_server,
            "runtime_dir": runtime_dir,
            "roster_names": names,
            "config": config,
        }


def _project_root():
    """The repo root: this file is ``<root>/server/phonedash.py``."""
    return Path(__file__).resolve().parent.parent
