"""phonekey -- where the phone's key lives between one run of the IDE and the next.

THE ONE SENTENCE THIS MODULE EXISTS FOR
---------------------------------------
**The person scans once, bookmarks it, and it keeps working.**

Before this module the key was minted fresh in ``PhoneAccessGate.__init__`` on
every process start. Everything about that was correct except its consequence:
the bookmark on the phone died at the next restart, silently, and what the phone
got back was a refusal it could not explain. ``phoneaccess`` had a test pinning
the key stable FOR THE LIFE OF THE PROCESS -- not wrong, just narrow, and that
narrowness is exactly why nobody noticed. It is widened, not deleted.

WHERE IT LIVES, AND WHY NOT IN THE REPO
---------------------------------------
>>> **A secret that ships inside the thing it protects protects nothing.** <<<
That rule already governs the banner (``server/phoneaccess.py``: the key is
never in the served bytes) and it governs the file just as hard. The IDE serves
assets out of the repo, so a key file anywhere under it is one path-traversal
bug or one careless ``git add`` away from being handed out.

So the default is OUTSIDE the repo, on the platform's own per-user state path,
which is where the loop already keeps its runtime state
(``tools/cc-relay/lib/config.py::default_runtime_dir``):

* Windows -- ``%LOCALAPPDATA%\\hyperrelay\\phone-key``
* POSIX   -- ``$XDG_STATE_HOME/hyperrelay/phone-key``, else
  ``~/.local/state/hyperrelay/phone-key``

No per-project slug, deliberately, unlike the loop's runtime directory. The
loop has one state directory PER PROJECT; this is ONE KEY PER PC, because the
thing it has to survive is the person's bookmark and there is only one phone
holding it. Running the IDE out of a second checkout must not hand the phone a
different key.

``HYPERRELAY_STATE_DIR`` overrides the directory. That is what the test suites
point at a temporary directory so no test ever reads, writes or resets the key
on the machine it is running on -- and it is the reason ``.gitignore`` carries
``phone-key`` as a second wall: an override pointing inside the repo must not
be able to make the secret committable.

WHAT IT REFUSES TO TRUST, STATED RATHER THAN INHERITED FROM THE FILESYSTEM
-------------------------------------------------------------------------
Reading a key is reading a credential off disk, so every doubtful shape mints a
fresh one instead of using it:

* missing, empty, or unreadable -- mint;
* not the shape a key has (anything outside ``[A-Za-z0-9_-]``, shorter than
  ``MIN_KEY_CHARS``, longer than ``MAX_KEY_CHARS``) -- mint. A key is read into
  a URL and drawn into a code; a file somebody dropped there is not one;
* on POSIX, owned by another user, or readable by group or other -- mint. The
  file is created ``0600`` and a mode that has drifted wider is a key other
  accounts on the machine may already have. On Windows there is no cheap
  portable equivalent and none is faked here: the directory is ``LOCALAPPDATA``,
  which is the platform's own per-user boundary, and that is the whole claim.

**Nothing here raises.** This is on the IDE's startup path. A key that cannot be
stored is kept in memory for this process, which is exactly the behaviour that
shipped before this module existed -- never worse, and never a process that
starts with no key at all.

WHEN THE KEY WAS MADE (phonelink, plan D3)
------------------------------------------
``mint()`` also writes ``phone-key.meta`` beside the key: a small JSON object
holding ``minted_at`` (epoch milliseconds) and, later, what
``server/phonelink.py`` notes about the address built from the key. The record
names the key it belongs to by a keyed hash (``key_tag``), never the key, and
it never holds the computer's name either (only a keyed hash of it). A key
with no record -- written before this existed -- or a record whose tag is not
this key's reads as "made before this was tracked": ``read_meta`` answers
``{}``. It is not a secret, but it is written at ``FILE_MODE`` like the key and
``.gitignore`` names it too, so an override pointing inside the repo cannot
make it committable.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import time
from pathlib import Path

#: The environment override, and the one knob. Used by both test suites.
ENV_DIR = "HYPERRELAY_STATE_DIR"

#: The file's name wherever the directory lands. ``.gitignore`` carries this
#: exact spelling, so the two must not drift -- ``tests/test_phoneaccess_bind.py``
#: pins them to each other.
KEY_FILENAME = "phone-key"

#: The record beside the key (plan D3). ``.gitignore`` names it too.
META_FILENAME = "phone-key.meta"

#: The label the record's key tag is hashed from. Never a secret.
META_LABEL = b"hyperrelay-phone-key-meta-v1"

#: How many random bytes a minted key carries. The same width ``phoneaccess``
#: has always used; importing it from there would be a circular import, so a
#: test pins the two numbers to each other instead.
KEY_BYTES = 24

#: The shape a stored key may have. ``secrets.token_urlsafe`` produces exactly
#: this alphabet.
#:
#: ADR-072 -- the bounds are not the enforcer. ``read()`` fails CLOSED: anything
#: this pattern does not match is discarded and a fresh key is minted, so a
#: shape nobody thought of costs a new key and never a trusted one.
MIN_KEY_CHARS = 16
MAX_KEY_CHARS = 512
KEY_SHAPE = re.compile(r"\A[A-Za-z0-9_\-]+\Z")

#: Read no more than this off disk. A key is ~32 characters; a file that is
#: megabytes long is not one, and slurping it to find that out is the bug.
READ_LIMIT_BYTES = 4096

#: The mode the file is created with, and the widest mode it may be read back
#: at. Owner read/write and nothing else.
FILE_MODE = 0o600


def default_dir():
    """The directory the key lives in on this machine.

    Resolved at every call rather than cached, so the environment override is
    honoured by a store that was constructed before the override was set --
    which is what an autouse test fixture does.
    """
    override = (os.environ.get(ENV_DIR) or "").strip()
    if override:
        return Path(os.path.expanduser(os.path.expandvars(override)))
    if os.name == "nt":
        base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    else:
        base = os.environ.get("XDG_STATE_HOME") or os.path.join(
            os.path.expanduser("~"), ".local", "state",
        )
    return Path(base) / "hyperrelay"


def key_tag(token):
    """Which key a record belongs to: a keyed hash, nothing that gives it back."""
    return hmac.new(str(token).encode("utf-8"), META_LABEL, hashlib.sha256).hexdigest()[:16]


def _is_well_shaped(candidate):
    """True when ``candidate`` looks like a key this module would have minted."""
    if not candidate:
        return False
    if not (MIN_KEY_CHARS <= len(candidate) <= MAX_KEY_CHARS):
        return False
    return bool(KEY_SHAPE.match(candidate))


def _owned_and_private(path):
    """POSIX only: True when the file is this user's and nobody else can read it.

    Windows has no ``st_uid`` worth the name and no mode bits that mean what
    they say, so it answers True there and the per-user ``LOCALAPPDATA``
    directory is the boundary instead. Stated, rather than left to whatever the
    filesystem happened to do.
    """
    if os.name == "nt":
        return True
    try:
        info = os.stat(path)
    except OSError:
        return False
    if hasattr(os, "getuid") and info.st_uid != os.getuid():
        return False
    return not (info.st_mode & 0o077)


class PhoneKeyStore:
    """The key on disk: read it, or mint and store a new one. Never raises.

    ``directory`` is resolved lazily on every access so a store built at import
    time still follows an override set afterwards.
    """

    def __init__(self, directory=None, clock=time.time):
        self._directory = Path(directory) if directory is not None else None
        self._clock = clock
        #: The record's fallback, exactly like ``_in_memory`` for the key.
        self._in_memory_meta = None
        #: The fallback when the disk will not hold it. Per-process, which is
        #: precisely the behaviour this module replaced -- so a machine that
        #: cannot store the key is no worse off than before, and the IDE still
        #: starts with a key.
        self._in_memory = None

    # -------------------------------------------------------------- where

    @property
    def directory(self):
        return self._directory if self._directory is not None else default_dir()

    @property
    def path(self):
        return self.directory / KEY_FILENAME

    @property
    def meta_path(self):
        return self.directory / META_FILENAME

    # ------------------------------------------------------------ reading

    def read(self):
        """The stored key, or None when there is not a trustworthy one.

        Every doubtful shape answers None rather than a key: see the module
        docstring for the list, which is the whole of it.
        """
        path = self.path
        try:
            if not path.is_file():
                return None
            if not _owned_and_private(path):
                return None
            with open(path, "rb") as handle:
                raw = handle.read(READ_LIMIT_BYTES + 1)
        except OSError:
            return None
        if len(raw) > READ_LIMIT_BYTES:
            return None
        try:
            candidate = raw.decode("ascii").strip()
        except UnicodeDecodeError:
            return None
        return candidate if _is_well_shaped(candidate) else None

    # ------------------------------------------------------------ writing

    def _write(self, token, path=None):
        """Put ``token`` on disk at ``FILE_MODE``. True when it landed.

        ``os.open`` with the mode rather than ``write_text`` + ``chmod``: the
        second shape leaves a window in which the file exists at the process
        umask, and the thing in it is the credential.
        """
        path = path or self.path
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC
            handle = os.open(str(path), flags, FILE_MODE)
            try:
                os.write(handle, token.encode("ascii"))
            finally:
                os.close(handle)
            if os.name != "nt":
                os.chmod(str(path), FILE_MODE)
            return True
        except OSError:
            return False

    def mint(self):
        """A NEW key, stored, and returned. This is what "Reset key" calls.

        The old key is overwritten rather than removed and then written: a
        reset that left no file behind and then failed to write one would hand
        the next start a fresh key anyway, but it would do it by accident. It
        returns the new key even when the disk refused it, because the caller
        has already promised the person a new code.
        """
        token = secrets.token_urlsafe(KEY_BYTES)
        self._in_memory = None if self._write(token) else token
        self.write_meta(token, {"minted_at": int(self._clock() * 1000)})
        return token

    # ------------------------------------------------------------ the record

    def read_meta(self, token):
        """The record for ``token``, or ``{}``. Never raises.

        ``{}`` for no record, a record that is not a JSON object, one larger
        than ``READ_LIMIT_BYTES``, or one whose tag is another key's.
        """
        found = None
        try:
            if self.meta_path.is_file() and _owned_and_private(self.meta_path):
                with open(self.meta_path, "rb") as handle:
                    raw = handle.read(READ_LIMIT_BYTES + 1)
                if len(raw) <= READ_LIMIT_BYTES:
                    found = json.loads(raw.decode("ascii"))
        except (OSError, ValueError):
            found = None
        for record in (found, self._in_memory_meta):
            if isinstance(record, dict) and record.get("key") == key_tag(token):
                return {k: v for k, v in record.items() if k != "key"}
        return {}

    def write_meta(self, token, fields):
        """Replace the record with ``fields`` for ``token``. True when it landed
        on disk; kept in memory for this process when it did not."""
        record = dict(fields, key=key_tag(token))
        landed = self._write(json.dumps(record, sort_keys=True), self.meta_path)
        self._in_memory_meta = None if landed else record
        return landed

    def minted_at(self, token):
        """When ``token`` was made, in epoch ms, or None when nobody recorded it."""
        value = self.read_meta(token).get("minted_at")
        return value if isinstance(value, int) and not isinstance(value, bool) else None

    def token(self):
        """The key this PC uses: the stored one, or a new one, stored.

        The ONE call the gate makes. It never returns None and never raises.
        """
        stored = self.read()
        if stored:
            return stored
        if self._in_memory:
            return self._in_memory
        return self.mint()
