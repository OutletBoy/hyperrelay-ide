"""phonemode_tailscale -- what this PC can say about Tailscale right now.

Split out of ``server/phonemode.py`` 2026-09-16, when that file reached 848
lines against a ~700-line soft limit. **Nothing changed in the move itself.**
The three-branch answer, the resolver's PATH-first order, the closed fallback
list and every provenance constant arrived here as the same code, relocated.

**``_self_name`` HAS changed since, later the same day**, and the move is part
of why: the defect it now fixes was raised before the split, travelled through
it untouched behind that sentence, and was only repaired when an origin
allow-list started reading its answer. A line saying nothing changed is not a
line saying nothing needed to.

WHY THIS IS ITS OWN MODULE AND NOT A SECTION
--------------------------------------------
``phonemode`` owns a SWITCH: a second listener, a gate, a key, and the sentences
the panel shows. Tailscale detection owns none of that. It answers one question
about the machine -- *can this PC be reached from away, and does it have the
software that would do it* -- by touching the world in three places (PATH, a
subprocess, the resolver) and it is the only thing in the feature that does.
Keeping it here means the switch's own file has no ``subprocess`` import at all.

THE SEAM IS THE MODULE, AND THE TESTS KNOW IT
---------------------------------------------
``_run_cli`` resolves the binary by looking ``_tailscale_cli`` up in **this
module's** globals, so a test that substitutes the resolver patches it HERE --
``server.phonemode_tailscale._tailscale_cli`` -- and never on ``phonemode``,
which merely re-exports the two names its own switch needs. A patch aimed at the
old home would land on a name nothing reads, and the test would go on passing
while measuring nothing. ``tests/test_phonemode.py`` imports these names from
this module for exactly that reason.

The public surface is ``detect_tailscale`` and ``TAILSCALE_ABSENT``; everything
else is the detail those two are built from.
"""

from __future__ import annotations

import ipaddress
import json
import os
import shutil
import socket
import subprocess

# --------------------------------------------------------------- constants

#: Tailscale hands out addresses from the carrier-grade-NAT range. The interface
#: sweep is the LAST detection branch (see ``detect_tailscale``) and this is the
#: only thing it can key on.
TAILSCALE_RANGE = ipaddress.ip_network("100.64.0.0/10")

#: Every Tailscale CLI call is bounded: detection runs each time the panel opens
#: and a hung CLI must never hang the panel.
CLI_TIMEOUT_SEC = 4.0

#: The command line's own name, asked of PATH first.
TAILSCALE_CLI_NAME = "tailscale"

#: Where to look when PATH has never heard of it, which is the ORDINARY case on
#: Windows: the installer does not put its directory on the PATH a
#: GUI-launched process inherits, so ``shutil.which`` answers None on a machine
#: where Tailscale is installed, signed in and working (measured on this PC
#: 2026-09-16). Resolving by bare name alone made every CLI call fail before it
#: left the house and reported a working Tailscale as absent.
#:
#: The set is CLOSED to the locations Tailscale's own installers write -- the
#: two Windows Program Files directories, the macOS app bundle, Homebrew, and
#: the two bin directories a Linux package writes. Anywhere else is a person's
#: own choice, and a person who chose it put it on PATH, which is asked first.
#: ``tests/test_phonemode.py`` holds the shape enforcer for this list (ADR-072).
TAILSCALE_CLI_FALLBACKS = (
    r"C:\Program Files\Tailscale\tailscale.exe",
    r"C:\Program Files (x86)\Tailscale\tailscale.exe",
    "/Applications/Tailscale.app/Contents/MacOS/Tailscale",
    "/opt/homebrew/bin/tailscale",
    "/usr/local/bin/tailscale",
    "/usr/bin/tailscale",
)

#: WHERE AN ANSWER CAME FROM, which is the thing the old payload threw away.
#: ``cli`` is the command line's own word. ``interface-sweep`` is the last-resort
#: guess: an address inside 100.64.0.0/10 on some interface of this machine.
#: They are not the same claim -- that range is shared carrier-grade-NAT space,
#: so a machine with no Tailscale at all can hold an address in it -- and a
#: caller that cannot tell them apart cannot tell a person what to do next.
TAILSCALE_SOURCE_CLI = "cli"
TAILSCALE_SOURCE_SWEEP = "interface-sweep"

#: HOW SURE THE NAME IS. ``cli``: the self node named this PC. ``absent``: the
#: command answered and carried no name, so the address is the honest thing to
#: build the code from. ``unreachable``: nobody was ever asked -- a failure, not
#: a finding, and it must not arrive looking like ``absent``.
TAILSCALE_NAME_FROM_CLI = "cli"
TAILSCALE_NAME_ABSENT = "absent"
TAILSCALE_NAME_UNREACHABLE = "unreachable"

#: The shape every detection answer has, and the answer itself when there is
#: nothing to find. One literal, so no caller has to know the key names.
#: ``source`` and ``name_source`` are None here because nothing was established:
#: an answer that says nothing must not carry provenance for a claim it is not
#: making.
TAILSCALE_ABSENT = {
    "installed": False,
    "ready": False,
    "name": None,
    "address": None,
    "source": None,
    "name_source": None,
}


# ----------------------------------------------------- Tailscale detection


def _tailscale_cli(which=None, exists=None):
    """The path to this machine's ``tailscale`` command line, or None.

    PATH first -- a person who installed their own copy, or a platform whose
    package manager does put it on PATH, gets theirs, and the list below never
    overrides a live answer. Then the places the vendor's installers write,
    because on Windows PATH does NOT have it: that is the whole of the defect
    this function exists for.

    Nothing is cached. Detection re-runs every time the panel opens, and step 3
    of "set up once" is *come back here, this box fills in by itself* -- a
    cached "not installed" would make that sentence false for exactly the person
    who just installed it. The cost is one PATH scan and at most six
    ``isfile`` calls.

    ``which`` and ``exists`` are the two places this touches the world, and are
    parameters for the same reason ``detect_tailscale``'s are: the interesting
    case is a machine whose PATH does not have the command, and that cannot be
    arranged on the machine running the tests.
    """
    which = which or shutil.which
    exists = exists or os.path.isfile
    try:
        on_path = which(TAILSCALE_CLI_NAME)
    except Exception:                            # noqa: BLE001 - never a trace
        on_path = None
    if on_path:
        return on_path
    for candidate in TAILSCALE_CLI_FALLBACKS:
        try:
            if exists(candidate):
                return candidate
        except Exception:                        # noqa: BLE001 - never a trace
            continue
    return None


def _run_cli(args):
    """Run one bounded ``tailscale`` command; return its stdout, or None.

    ``args[0]`` is the command's NAME, and it is resolved to a real path here --
    at the one place the command is actually spawned, so no caller can hand a
    bare name to a PATH that does not have it. With no binary to run, nothing is
    spawned at all.

    Every failure shape collapses to None -- not installed, not resolvable,
    non-zero exit, hung past the timeout, killed. Detection runs every time the
    panel opens, on a machine that may not have the command at all, so this
    never raises and never shows the person an error from a program they did
    not ask to run (decision 3: "never a stack trace"). A None here is
    therefore NOT evidence of absence: ``detect_tailscale`` asks
    ``_tailscale_cli`` separately for that, and the two answers are reported
    apart.
    """
    argv = list(args)
    if argv and argv[0] == TAILSCALE_CLI_NAME:
        binary = _tailscale_cli()
        if not binary:
            return None
        argv[0] = binary
    try:
        completed = subprocess.run(
            argv,
            capture_output=True,
            text=True,
            timeout=CLI_TIMEOUT_SEC,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except Exception:                            # noqa: BLE001 - see docstring
        return None
    if completed.returncode != 0:
        return None
    return completed.stdout or ""


def _local_addresses():
    """Every IPv4 address this machine answers on, best effort.

    The last detection branch is the only caller. Asking the resolver for this
    machine's own name is the portable way to ask, and on Windows it reports
    the Tailscale adapter's address beside the wifi one.
    """
    try:
        infos = socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)
    except Exception:                            # noqa: BLE001 - best effort
        return []
    return [info[4][0] for info in infos]


def _self_name(status_text):
    """This PC's own Tailscale name out of ``status --json``, or None.

    >>> ``Self.DNSName`` OFF THE PARSED DOCUMENT, NEVER A PATTERN OVER ITS
    TEXT. <<< A real ``status --json`` carries a ``DNSName`` for ``Self`` AND
    one for every peer the tailnet can see, so the FIRST one in the text is
    this machine's name only while Tailscale happens to serialise ``Self``
    before ``Peer``. That order belongs to Tailscale; nothing here can pin it,
    and on this machine on 2026-09-16 the document was 4,566 bytes with two
    such keys. Reading the first match was therefore right by accident, and
    the accident now decides an ORIGIN ALLOW-LIST
    (``server/origin_guard.py`` ``derived_identity``): the wrong answer admits
    another machine on the tailnet and 403s the owner's own printed bookmark.

    The trailing dot that comes with a fully-qualified name is taken off: this
    name goes straight into the URL the from-anywhere code encodes, and a stray
    dot would be baked into every code this PC ever draws.

    Falsy input (``None`` or ``""``) returns None -- absent, not an error.
    That path is reachable: ``_run_cli`` returns ``""`` on a zero-exit empty
    reply. Raises ``ValueError`` when the answer is not a status document at
    all -- truncated, unparseable, or some other program's output. >>> THERE
    IS DELIBERATELY NO FALL-BACK TO A PATTERN. <<< A cut-off document still
    contains a peer's ``DNSName``, so a fall-back would put a neighbour's name
    in the allow-list out of a reply that was never an answer. The caller
    reports that the way it reports a command line it could not reach.
    Returns None for a document that parses and simply carries no name here:
    that is a finding, and the address still carries the code.
    """
    if not status_text:
        return None
    document = json.loads(status_text)           # ValueError -- see docstring
    if not isinstance(document, dict):
        raise ValueError("tailscale status --json was not an object")
    own = document.get("Self")
    if not isinstance(own, dict):
        return None
    name = own.get("DNSName")
    if not isinstance(name, str):
        return None
    return name.strip().rstrip(".") or None


def _name_and_source(status_text):
    """``(name, name_source)`` for whatever ``status --json`` returned.

    Three answers, and the whole reason this is its own function is that they
    must not be allowed to look alike:

    * ``None`` -- the command could not be asked at all. UNREACHABLE.
    * a document that will not parse -- it answered with something that is not
      the document it promises. Nobody established a name either, so this is
      the SAME report: UNREACHABLE. Never ``absent``, which would claim the
      self node genuinely has no name, and never a guess hunted out of the
      text (see ``_self_name``).
    * a real document -- the name if ``Self`` carries one, ABSENT if not. That
      is a finding, not a failure, and the address still carries the code.
    """
    if status_text is None:
        return None, TAILSCALE_NAME_UNREACHABLE
    try:
        name = _self_name(status_text)
    except ValueError:
        return None, TAILSCALE_NAME_UNREACHABLE
    return name, TAILSCALE_NAME_FROM_CLI if name else TAILSCALE_NAME_ABSENT


def detect_tailscale(run=_run_cli, addresses=_local_addresses, cli=_tailscale_cli):
    """What this PC can say about Tailscale right now, in three branches.

    Re-run every time the panel opens, which is what makes step 3 of "set up
    once" -- *come back here, this box fills in by itself* -- a true sentence
    rather than an aspirational one.

    1. **the command answers with an address**: installed AND signed in. The
       name comes from ``status --json`` when that answers too; the address
       carries the code when it does not, and ``name_source`` says which.
    2. **the command answers with nothing**: installed, NOT signed in. It gets
       its own branch because folding it into "not installed" would send the
       person off to re-install software they already have -- section 6's
       honest middle state.
    3. **no answer from the command**: sweep this machine's own addresses for
       one inside 100.64.0.0/10. Tailscale can be running with its command line
       unreachable, and an address in that range is the thing that actually
       matters for reaching this PC.

    **``installed`` is the BINARY's answer and nothing else** (``cli()``), never
    the sweep's. The sweep can only establish that an address in a range exists
    on an interface, and 100.64.0.0/10 is shared carrier-grade-NAT space -- a
    machine with no Tailscale at all can hold one. Reporting the guess as the
    strong claim is what made the difference unrecoverable for every caller
    downstream, so the two now arrive apart: ``installed`` for the software,
    ``ready`` for whether this PC can be reached, ``source`` for which of them
    answered. A CLI that answers is itself proof of a binary, so a resolver that
    missed one is corrected by the answer.

    A command that hangs past ``CLI_TIMEOUT_SEC``, or fails, is NOT absence: the
    binary is still resolvable, so the answer stays "installed, not ready" and
    the person is never sent to re-install what they have.

    ``run``, ``addresses`` and ``cli`` are the three places this function
    touches the world, and they are parameters so every branch can be driven
    without patching ``subprocess`` wholesale -- a substitution that coarse
    could not tell the two commands apart -- and without the answer depending on
    whether the machine running the tests happens to have Tailscale.

    Returns ``{"installed": bool, "ready": bool, "name": str|None,
    "address": str|None, "source": str|None, "name_source": str|None}``.
    ``ready`` is the only field the panel branches on.
    """
    try:
        binary = cli()
    except Exception:                            # noqa: BLE001 - never a trace
        binary = None

    answer = run([TAILSCALE_CLI_NAME, "ip", "-4"])
    if answer is not None:
        first = ((answer or "").strip().splitlines() or [""])[0].strip()
        if first:
            name, name_source = _name_and_source(
                run([TAILSCALE_CLI_NAME, "status", "--json"])
            )
            return {
                "installed": True,
                "ready": True,
                "name": name,
                "address": first,
                "source": TAILSCALE_SOURCE_CLI,
                "name_source": name_source,
            }
        return {
            "installed": True,
            "ready": False,
            "name": None,
            "address": None,
            "source": TAILSCALE_SOURCE_CLI,
            "name_source": None,
        }

    try:
        candidates = addresses() or []
    except Exception:                            # noqa: BLE001 - never a trace
        candidates = []
    for candidate in candidates:
        try:
            if ipaddress.ip_address(str(candidate)) in TAILSCALE_RANGE:
                return {
                    "installed": binary is not None,
                    "ready": True,
                    "name": None,
                    "address": str(candidate),
                    "source": TAILSCALE_SOURCE_SWEEP,
                    "name_source": None,
                }
        except ValueError:
            continue

    #: Nothing answered and nothing was found. The binary may still be on the
    #: disk -- a stopped daemon, or a command that hung -- and that is the
    #: honest middle state, not the download page.
    return dict(TAILSCALE_ABSENT, installed=binary is not None)
