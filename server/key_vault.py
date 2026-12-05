"""The key vault: where HyperRelay keeps API keys, and the only two ways a key is used.

keymove part a (docs/PLANS/key-wallet/2026-11-21-keymove-keys-live-in-the-windows-vault-and-are-used-never-seen.md,
V1 + V2). Guide: docs/Master-Project-Guide/rebuild/architecture/key-vault.md.

USE, NOT SEE: a key goes in with ``Vault.put`` and comes out only inside ``header_for`` (one request's headers) or
``child_env`` (one child process's environment); there is no ``get``. Both results hide values from repr/str and
refuse pickling; an error never quotes a value and is raised outside any ``except`` with the value dropped.
WHERE: Windows Credential Manager (this user on this PC, ``HyperRelay:<project>:<key>``), else a DPAPI file in
``%LOCALAPPDATA%\\HyperRelay\\vault`` (lib/keyvault.py's format), else memory for this run -- never plain text.
Standard library and ctypes only, no server imports: the loop loads this file by path.
"""
from __future__ import annotations

import contextlib
import ctypes
import hashlib
import json
import os
import re
import sys
import threading
import time
import unicodedata
from collections.abc import Mapping
from urllib.parse import unquote_to_bytes

if os.name == "nt":
    import msvcrt
else:
    import fcntl

MAX_VALUE = 65536                     # longer than any API key or service-account file
MAX_NAME = 200
PREVIEW_HIDDEN_MIN = 16
_FP_LABEL = b"hyperrelay-key-fingerprint-v1\0"   # server/api_key_store.py's; a parity test holds them equal

REMOVED_WORDS = "This key was removed; add it again in Settings."
REF_SHAPE = "vault:<project>/<key>"
INNER_BREAK_WORDS = "That key has a line break in the middle; paste it again on one line."
INVISIBLE_WORDS = ("That key holds an invisible or control character (often picked up when copying from a web page "
                   "or a document); paste it again.")
INDEX_WORDS = "The vault's name list could not be read; nothing was changed."
BUSY_WORDS = "Another program (often a virus scanner) has it open; try again in a moment."


class VaultError(RuntimeError):
    """A refusal or failure of the vault. Its words name a ref, never a value."""


def _load_backends():
    """server/key_vault_backends.py, as the package's module or, when this file was loaded by path, by path."""
    if __package__:
        from . import key_vault_backends as module
        return module
    import importlib.util
    name = __name__ + "_backends"
    if name not in sys.modules:
        spec = importlib.util.spec_from_file_location(
            name, os.path.join(os.path.dirname(os.path.abspath(__file__)), "key_vault_backends.py"))
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        try:
            spec.loader.exec_module(module)
        except BaseException:
            del sys.modules[name]
            raise
    return sys.modules[name]


_backends = _load_backends()
MAGIC, TARGET_PREFIX, TEST_TARGET_PREFIX = _backends.MAGIC, _backends.TARGET_PREFIX, _backends.TEST_TARGET_PREFIX
CRED_BLOB_LIMIT, CREDMAN_WORDS = _backends.CRED_BLOB_LIMIT, _backends.CREDMAN_WORDS
FILE_WORDS, RUN_ONLY_WORDS = _backends.FILE_WORDS, _backends.RUN_ONLY_WORDS
_Refused, _Unreadable = _backends._Refused, _backends._Unreadable
_credman_api, _check_target = _backends._credman_api, _backends._check_target
_CredentialManager, _DpapiFile, _RunOnly = _backends._CredentialManager, _backends._DpapiFile, _backends._RunOnly
_read_sealed, _write_sealed = _backends._read_sealed, _backends._write_sealed


# -- names and refs --------------------------------------------------------
_SAFE = frozenset("abcdefghijklmnopqrstuvwxyz0123456789._-")
_ENCODED = re.compile(r"(?:[a-z0-9._-]|%[0-9A-F]{2})+")
_REF = re.compile(r"vault:(%s)/(%s)" % (_ENCODED.pattern, _ENCODED.pattern))
_TOKEN = re.compile(r"[!#$%&'*+.^_`|~0-9A-Za-z-]+")      # a header name
_LINE_BREAK = re.compile(r"[\r\n\x00]")
_ENV_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_THREAD_LOCK = threading.RLock()   # the write lock when a vault has no folder


def _encode(name, what):
    """[a-z0-9._-] kept, every other character (capitals too: Credential Manager's names are case-blind) as
    %XX of its UTF-8 bytes, after NFC -- one name, one spelling."""
    if not isinstance(name, str):
        raise VaultError("A %s must be text." % what)
    name = unicodedata.normalize("NFC", name)
    if not name or len(name) > MAX_NAME:
        raise VaultError("A %s must be 1 to %d characters." % (what, MAX_NAME))
    if name != name.strip() or any(unicodedata.category(c) == "Cc" for c in name):
        raise VaultError("A %s cannot start or end with a space or hold a line break or tab." % what)
    return "".join(c if c in _SAFE else "".join("%%%02X" % b for b in c.encode("utf-8")) for c in name)


def _decode(text):
    return unquote_to_bytes(text).decode("utf-8")


def _not_a_ref(ref, provider):
    seen = fingerprint(ref) if isinstance(ref, str) else "not text"
    return VaultError("That is not a vault key reference (%s; it should look like %s)%s." % (
        seen, REF_SHAPE, " for %s" % provider if provider else ""))


def parse_ref(ref, provider=None):
    """``vault:<project>/<key>`` -> (project id, key id). Only the canonical spelling parses; what does not is
    never echoed back."""
    m = _REF.fullmatch(ref) if isinstance(ref, str) else None
    if m is None:
        raise _not_a_ref(ref, provider)
    try:
        project, key_id = _decode(m.group(1)), _decode(m.group(2))
        canonical = (_encode(project, "project id"), _encode(key_id, "key name")) == m.groups()
    except (UnicodeDecodeError, VaultError):
        canonical = False
    if not canonical:
        raise _not_a_ref(ref, provider)
    return project, key_id


def _ref_of(target):
    _, project, key = target.split(":")
    return "vault:%s/%s" % (project, key)


# -- fingerprint and preview (server/api_key_store.py's rules) -------------
try:   # the one prefix table, beside this file; missing means no label in a preview
    with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "api_key_prefixes.json"),
              "r", encoding="utf-8") as _table:
        _PREFIXES = [row["prefix"] for row in json.load(_table)["prefixes"]]
except (OSError, ValueError, KeyError, TypeError):
    _PREFIXES = []


def fingerprint(raw):
    """``k_`` + 20 hex of a SHA-256: one key, one id, never turned back into the key."""
    return "k_" + hashlib.sha256(_FP_LABEL + raw.encode("utf-8")).hexdigest()[:20]


def preview(raw):
    """At most the provider's label and the last four characters; PREVIEW_HIDDEN_MIN always hidden."""
    if len(raw) < PREVIEW_HIDDEN_MIN + 4:
        return "..." + raw[-2:] if len(raw) >= PREVIEW_HIDDEN_MIN + 2 else "..."
    value = raw.strip()
    head = next((p for p in _PREFIXES if value.startswith(p)), "")
    if len(raw) - len(head) - 4 < PREVIEW_HIDDEN_MIN:
        head = ""
    return head + "..." + raw[-4:]


# -- the envelope every backend stores --------------------------------------
def _pack(target, value, provider, seq=0):
    """``seq`` counts this target's writes: the newest copy is the highest ``seq``, whatever the clock did."""
    return json.dumps({"v": 1, "target": target, "provider": provider, "seq": seq,
                       "written_ns": time.time_ns(), "key": value}).encode("utf-8")


def _unpack(blob):
    entry = json.loads(blob.decode("utf-8"))
    if not (isinstance(entry, dict) and isinstance(entry.get("key"), str)
            and isinstance(entry.get("target"), str) and isinstance(entry.get("written_ns"), int)
            and type(entry.setdefault("seq", 0)) is int):
        raise ValueError("not a vault entry")
    return entry


def _newest(pair):
    return (pair[0]["seq"], pair[0]["written_ns"])


_BREAKS = frozenset("\n\r\x0b\x0c\x1c\x1d\x1e\x85\u2028\u2029")   # every line boundary str.splitlines knows


def _clean_value(value):
    """A pasted key, trimmed of outer whitespace (as server/api_key_store.py does before it fingerprints); a line
    break or an invisible character left inside is refused, never stored."""
    if not isinstance(value, str):
        raise VaultError("A key must be text; paste the whole key.")
    value = value.strip()
    if not value:
        raise VaultError("An empty key cannot be stored; paste the whole key.")
    if len(value) > MAX_VALUE:
        raise VaultError("That is longer than any API key (%d characters at most)." % MAX_VALUE)
    if any(c in _BREAKS for c in value):
        raise VaultError(INNER_BREAK_WORDS)
    if any(unicodedata.category(c) in ("Cc", "Cf") for c in value):
        raise VaultError(INVISIBLE_WORDS)
    return value


def _clean_provider(provider):
    if provider is None:
        return ""
    if (not isinstance(provider, str) or len(provider) > MAX_NAME
            or any(unicodedata.category(c) in ("Cc", "Cf", "Zl", "Zp") for c in provider)):
        raise VaultError("A provider name must be text of at most %d characters, on one line." % MAX_NAME)
    return provider.strip()


def _check_extra(extra, header):
    """``header_for``'s other headers: names a header can hold, one-line text values, no name twice (names are
    case-blind) and never the key's own header. Words name a header, never a value."""
    if extra is None:
        return {}
    if not isinstance(extra, Mapping):
        raise VaultError("Other headers must be given as a mapping of header name to text.")
    seen, out = {header.lower()}, {}
    for name, text in extra.items():
        if not isinstance(name, str) or not _TOKEN.fullmatch(name):
            raise VaultError("That is not a valid header name.")
        if name.lower() in seen:
            raise VaultError("The header %s is given twice (header names ignore capitals), or is the key's own "
                             "header, which the vault sets." % name)
        if not isinstance(text, str) or _LINE_BREAK.search(text):
            raise VaultError("The header %s must be text on one line." % name)
        seen.add(name.lower())
        out[name] = text
    return out


def default_backends(folder, platform=None):
    """Credential Manager, then the DPAPI file; on any other OS memory for this run only."""
    if (platform or sys.platform) != "win32":
        return [_RunOnly()]
    return ([_CredentialManager()] if _credman_api() is not None else []) + [_DpapiFile(folder)]


# -- the vault folder ------------------------------------------------------
_VARIABLE = re.compile(r"%[A-Za-z_][A-Za-z0-9_()]*%|\$\{?[A-Za-z_]")


def default_folder():
    """``HYPERRELAY_VAULT_DIR`` when set, else ``%LOCALAPPDATA%\\HyperRelay\\vault``."""
    setting = os.environ.get("HYPERRELAY_VAULT_DIR")
    if setting:
        return setting
    base = os.environ.get("LOCALAPPDATA") or os.path.join(os.path.expanduser("~"), "AppData", "Local")
    return os.path.join(base, "HyperRelay", "vault")


def default_project_id():
    return os.environ.get("HYPERRELAY_PROJECT_ID") or "hyperrelay"


def _drive_is_remote(path):
    drive = os.path.splitdrive(path)[0] if sys.platform == "win32" else ""
    return bool(drive) and ctypes.windll.kernel32.GetDriveTypeW(drive + "\\") == 4   # DRIVE_REMOTE


def _check_folder(folder, project_root):
    """A full local path, not network or device, not inside the project nor holding it; nothing expanded."""
    if not isinstance(folder, str) or not folder:
        raise VaultError("The vault folder is not set.")
    if folder.startswith(("\\\\", "//")):
        raise VaultError("The vault folder must be on this PC, not a network or device path: %s" % folder)
    if _VARIABLE.search(folder):
        raise VaultError("The vault folder setting holds a variable that is not filled in; give a full path: %s"
                         % folder)
    if not (os.path.isabs(folder) and (sys.platform != "win32" or re.match(r"[A-Za-z]:[\\/]", folder))):
        raise VaultError("The vault folder must be a full path, not %s" % folder)
    folder = os.path.realpath(folder)
    if folder.startswith(("\\\\", "//")) or _drive_is_remote(folder):
        raise VaultError("The vault folder must be on this PC, not a network or device path: %s" % folder)
    if project_root:
        root, mine = os.path.normcase(os.path.realpath(project_root)), os.path.normcase(folder)
        try:
            common = os.path.commonpath([root, mine])
        except ValueError:
            common = None
        if common in (root, mine):
            raise VaultError("The vault folder and the project folder cannot hold one another "
                             "(a copy or zip of the project would carry the vault): %s" % folder)
    return folder


@contextlib.contextmanager
def _folder_lock(folder, timeout):
    """One writer at a time across processes; fails closed when busy."""
    os.makedirs(folder, exist_ok=True)
    fd = os.open(os.path.join(folder, ".lock"), os.O_RDWR | os.O_CREAT, 0o600)
    deadline, locked = time.monotonic() + timeout, False
    try:
        while not locked:
            try:
                os.lseek(fd, 0, 0)
                if os.name == "nt":
                    msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                else:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                locked = True
            except OSError:
                if time.monotonic() >= deadline:
                    raise VaultError("The vault is busy -- another HyperRelay is writing to it. "
                                     "Try again in a moment.") from None
                time.sleep(0.02)
        yield
    finally:
        if locked and os.name == "nt":
            os.lseek(fd, 0, 0)
            msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
        os.close(fd)   # closing the file also releases flock


class _Hidden(dict):
    """A dict whose repr and str name what it holds (names, fingerprints) without its key values."""

    __slots__ = ("_hidden", "_kind", "__weakref__")

    def __init__(self, kind, data, hidden):
        super().__init__(data)
        self._kind, self._hidden = kind, dict(hidden)   # name -> fingerprint

    def _label(self):
        shown = ", ".join("%s=(hidden key %s)" % pair for pair in sorted(self._hidden.items()))
        return "%s: %d entr%s; %s" % (self._kind, len(self), "y" if len(self) == 1 else "ies", shown)

    def __repr__(self):
        return "<%s>" % self._label()

    __str__ = __repr__

    def copy(self):
        return _Hidden(self._kind, self, self._hidden)

    __copy__ = copy
    __deepcopy__ = lambda self, memo: self.copy()   # noqa: E731

    def _merged(self, first, second):
        hidden = dict(self._hidden)
        for side in (first, second):
            hidden.update(getattr(side, "_hidden", None) or {})
        out = _Hidden(self._kind, first, hidden)
        out.update(second)
        return out

    def __or__(self, other):   # h | {...}: still hidden (a plain dict's | would show the key)
        return self._merged(self, other) if isinstance(other, Mapping) else NotImplemented

    def __ror__(self, other):   # {...} | h: Python asks this subclass first
        return self._merged(other, self) if isinstance(other, Mapping) else NotImplemented

    def __ior__(self, other):
        self.update(other)
        self._hidden.update(getattr(other, "_hidden", None) or {})
        return self

    def __reduce_ex__(self, protocol):
        raise TypeError("A %s holding a key cannot be pickled or saved." % self._kind)


class Vault:
    """One project's keys: ``put`` stores, ``header_for`` / ``child_env`` use, the rest returns words."""

    def __init__(self, project_id, backends=None, folder=None, project_root=None, lock_timeout=5.0):
        self._project = _encode(project_id, "project id")
        if folder is not None or backends is None:
            folder = _check_folder(folder if folder is not None else default_folder(), project_root)
        self._folder = folder
        self._backends = list(backends) if backends is not None else default_backends(folder)
        self._lock_timeout = lock_timeout
        self._memory_index = {}   # the name index when it cannot be sealed in a folder

    @property
    def project_id(self):
        return _decode(self._project)

    @property
    def folder(self):
        return self._folder

    @property
    def available(self):
        return any(b.name != _RunOnly.name for b in self._backends if b.available())

    def ref_for(self, key_id):
        return "vault:%s/%s" % (self._project, _encode(key_id, "key name"))

    def _prefix(self):
        return "%s:%s:" % (TARGET_PREFIX, self._project)

    def _target(self, ref, provider=None):
        project, key_id = parse_ref(ref, provider)
        if _encode(project, "project id") != self._project:
            raise VaultError("The key %s belongs to another project (%s); this project cannot use it."
                             % (ref, project))
        return self._prefix() + _encode(key_id, "key name")

    def _lock(self):
        return _folder_lock(self._folder, self._lock_timeout) if self._folder else _THREAD_LOCK

    def _sealed_index(self):
        return bool(self._folder) and sys.platform == "win32"

    def _names_path(self):
        return os.path.join(self._folder, "names.enc")

    def _read_index(self):
        """({target: "kept" | "removed"}, problem) -- names only, sealed in the folder, so listing never enumerates
        Credential Manager and a stale ref gets the right words. ``problem`` is None, "busy" (held open or not
        given by the disk: never read as empty) or "damaged"; a missing list is an empty one."""
        if not self._sealed_index():
            return dict(self._memory_index), None
        try:
            blob = _read_sealed(self._names_path())
            names = json.loads(blob.decode("utf-8")) if blob is not None else {}
        except _Unreadable:
            return None, "busy"
        except (_Refused, ValueError):
            return None, "damaged"
        except Exception:   # not known to be damaged: never set aside
            return None, "busy"
        if not isinstance(names, dict):
            return None, "damaged"
        return {t: s for t, s in names.items() if isinstance(t, str) and s in ("kept", "removed")}, None

    def _index(self):
        """The name list for words only (a removed key's words); one that cannot be read is unknown, not empty."""
        return self._read_index()[0] or {}

    def _index_for_write(self):
        """The list a put or remove rewrites, read first under the vault lock. One held open or damaged is never
        overwritten: a damaged one is kept aside (``names.damaged-<ns>.enc``) and the call refused with words."""
        index, problem = self._read_index()
        if problem == "busy":
            raise VaultError("%s %s" % (INDEX_WORDS, BUSY_WORDS))
        if problem == "damaged":
            aside = os.path.join(self._folder, "names.damaged-%d-%s.enc" % (time.time_ns(), os.urandom(4).hex()))
            try:
                os.replace(self._names_path(), aside)
                then = ("The damaged list was kept aside in the vault folder; try again to start a new list (keys "
                        "already stored still work).")
            except OSError:
                then = BUSY_WORDS
            raise VaultError("%s %s" % (INDEX_WORDS, then))
        return index

    def _mark(self, index, target, state):
        """Record a name's state in the list ``_index_for_write`` read (under the vault lock). The key itself is
        the truth: a mark that fails to write is not raised, but returned as False so the caller can say so."""
        if index.get(target) != state:
            index[target] = state
            if not self._sealed_index():
                self._memory_index = index
            else:
                try:
                    _write_sealed(self._names_path(), json.dumps(index).encode("utf-8"))
                except Exception:
                    return False
        return True

    def _entries(self, target):
        """(whole entries newest first -- by write sequence, not the clock -- with their backend, [where a copy is
        held open], [where a copy is damaged])."""
        entries, busy, damaged, blob = [], [], [], None
        for backend in self._backends:
            if not backend.available():
                continue
            try:
                blob = backend.read(target)
                if blob is not None:
                    entries.append((_unpack(blob), backend))
            except _Unreadable:
                busy.append(backend.where)
            except Exception:
                damaged.append(backend.where)
        blob = None
        entries.sort(key=_newest, reverse=True)
        return entries, busy, damaged

    def _entry(self, target, ref, provider):
        """The newest whole entry for ``target`` across backends. Raises words only."""
        entries, busy, damaged = self._entries(target)
        if entries and not busy and not damaged:
            return entries[0]
        entries = None   # a held or damaged copy may be the newest: never answer with an older one
        if busy:
            failure = "The stored copy of %s could not be read right now (%s). %s" % (ref, "; ".join(busy), BUSY_WORDS)
        elif damaged:
            failure = ("The stored copy of %s is damaged and cannot be opened (%s); add the key again."
                       % (ref, "; ".join(damaged)))
        elif self._index().get(target) == "removed":
            failure = "%s (%s)" % (REMOVED_WORDS, ref)
        else:
            failure = "No key %s is in the vault%s; add it in Settings." % (
                ref, " for %s" % provider if provider else "")
        raise VaultError(failure)

    def _info(self, ref, entry, backend):
        return {"ref": ref, "key_id": parse_ref(ref)[1], "provider": entry.get("provider") or "",
                "fingerprint": fingerprint(entry["key"]), "preview": preview(entry["key"]),
                "where": backend.where, "stored_in": backend.name}

    def put(self, key_id, value, provider=""):
        """Store ``value`` as ``key_id``; returns its ref, fingerprint, preview and where -- never the value."""
        failure, info = None, None
        try:
            target = self._target(self.ref_for(key_id))
            provider = _clean_provider(provider)
            value = _clean_value(value)
            with self._lock():
                info = self._place(target, value, provider, self._index_for_write())
        except VaultError as exc:
            failure = str(exc)
        except Exception as exc:
            failure = "The key could not be stored (%s)." % type(exc).__name__
        value = None
        if failure is not None:
            raise VaultError(failure)
        return info

    def _place(self, target, value, provider, index):
        entries, busy, _damaged = self._entries(target)
        seq = max([entry["seq"] for entry, _backend in entries] or [0]) + 1
        entries = None
        if busy:
            raise VaultError("The key %s could not be stored: a stored copy could not be read right now (%s). %s"
                             % (_ref_of(target), "; ".join(busy), BUSY_WORDS))
        blob, placed, refusals, info = _pack(target, value, provider, seq), None, [], None
        for backend in self._backends:
            if not backend.available():
                continue
            try:
                backend.write(target, blob)
                placed = backend
                break
            except _Refused as exc:
                refusals.append("%s: %s" % (backend.name, exc))
            except Exception as exc:
                refusals.append("%s: %s" % (backend.name, type(exc).__name__))
        if placed is not None:
            info = self._info(_ref_of(target), _unpack(blob), placed)
            for other in self._backends:   # one entry: drop a stale copy elsewhere
                if other is not placed and other.available():
                    with contextlib.suppress(Exception):
                        other.delete(target)
            info["listed"] = self._mark(index, target, "kept")   # False: stored and usable, not in list_keys
        blob = value = None
        if info is None:
            raise VaultError("The key %s could not be stored: %s." % (
                _ref_of(target), "; ".join(refusals) or "no vault is available on this system"))
        return info

    def describe(self, ref, provider=None):
        entry, backend = self._entry(self._target(ref, provider), ref, provider)
        return self._info(ref, entry, backend)

    def where(self, ref):
        return self.describe(ref)["where"]

    def list_keys(self):
        """This project's kept keys (value-free fields); one that will not open carries ``problem`` words."""
        index, problem = self._read_index()
        if problem is not None:
            raise VaultError("The vault's name list could not be read. %s" % (
                BUSY_WORDS if problem == "busy" else
                "It is damaged; adding or removing a key sets it aside and starts a new one."))
        found = []
        for target, state in sorted(index.items()):
            if state == "kept" and target.startswith(self._prefix()):
                try:
                    found.append(self.describe(_ref_of(target)))
                except VaultError as exc:
                    found.append({"ref": _ref_of(target), "problem": str(exc)})
        return found

    def remove(self, ref):
        """Delete from every backend and record the name as removed; True when a copy or a listed name went
        (a name listed as kept that no store holds -- deleted in Windows' own screen -- is cleared too). False only
        when there was no such key; a backend that refuses raises words (the key may still be stored)."""
        target, gone, refusals = self._target(ref), False, []
        with self._lock():
            index = self._index_for_write()
            for backend in self._backends:
                if backend.available():
                    try:
                        gone = backend.delete(target) or gone
                    except _Refused as exc:
                        refusals.append("%s: %s" % (backend.name, exc))
                    except Exception as exc:
                        refusals.append("%s: %s" % (backend.name, type(exc).__name__))
            if refusals:
                raise VaultError("The key %s could not be removed (%s); it may still be stored. Try again in a "
                                 "moment." % (ref, "; ".join(refusals)))
            gone = gone or index.get(target) == "kept"
            if gone:
                self._mark(index, target, "removed")
        return gone

    def header_for(self, ref, header="Authorization", prefix="Bearer ", provider=None, extra=None):
        """Headers for ONE request, built at the call: ``{header: prefix + key}`` plus ``extra`` (the request's other
        headers, merged inside so the key stays hidden). Never keep, log or spread them."""
        if not isinstance(header, str) or not _TOKEN.fullmatch(header):
            raise VaultError("That is not a valid header name.")
        if not isinstance(prefix, str) or _LINE_BREAK.search(prefix):
            raise VaultError("A header prefix cannot hold a line break.")
        others = _check_extra(extra, header)
        target = self._target(ref, provider)

        def build(values):
            if _LINE_BREAK.search(values[0]):
                raise VaultError("The key %s holds a line break, so it cannot go in a header; add it again." % ref)
            data = dict(others)
            data[header] = prefix + values[0]
            return _Hidden("request headers", data, {header: fingerprint(values[0])})
        return self._use([(target, ref)], provider, build)

    def child_env(self, refs, base=None):
        """The environment for ONE child process: ``base`` (default this process's) plus each ``NAME -> ref``.
        Never keep or log it."""
        if not isinstance(refs, dict) or not refs:
            raise VaultError("Name at least one variable and the key it carries.")
        if not all(isinstance(name, str) and _ENV_NAME.fullmatch(name) for name in refs):
            raise VaultError("That is not a valid environment variable name.")
        folded = [n.upper() for n in refs] if os.name == "nt" else list(refs)
        if len(set(folded)) != len(folded):
            raise VaultError("Two variables differ only in capitals; Windows treats them as one.")
        pairs, names = [(self._target(ref), ref) for ref in refs.values()], list(refs)

        def build(values):
            env = dict(os.environ if base is None else base)
            for name, value, (_, ref) in zip(names, values, pairs):
                if "\x00" in value:
                    raise VaultError("The key %s holds a NUL character, so it cannot go in an environment." % ref)
                for old in [k for k in env if os.name == "nt" and k.upper() == name.upper()]:
                    del env[old]
                env[name] = value
            return _Hidden("child environment", env, {n: fingerprint(v) for n, v in zip(names, values)})
        return self._use(pairs, None, build)

    def _use(self, pairs, provider, build):
        """Read each value, build the result, drop the values; a failure is raised after, outside an except."""
        failure, out, values = None, None, []
        try:
            for target, ref in pairs:
                values.append(self._entry(target, ref, provider)[0]["key"])
            out = build(values)
        except VaultError as exc:
            failure = str(exc)
        except Exception as exc:
            failure = "A key could not be used (%s)." % type(exc).__name__
        values = None
        if failure is not None:
            raise VaultError(failure)
        return out


_DEFAULT = None   # the process's own vault
_DEFAULT_LOCK = threading.Lock()


def configure(project_id=None, **options):
    """Set this process's vault (part b calls it once at start). ``project_root`` defaults to the project this file
    sits in, so a vault folder setting inside the project is refused on the default path too."""
    global _DEFAULT
    options.setdefault("project_root", os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    with _DEFAULT_LOCK:
        _DEFAULT = Vault(project_id or default_project_id(), **options)
        return _DEFAULT


def default_vault():
    return _DEFAULT if _DEFAULT is not None else configure()


def header_for(ref, **options):
    return default_vault().header_for(ref, **options)


def child_env(refs, **options):
    return default_vault().child_env(refs, **options)
