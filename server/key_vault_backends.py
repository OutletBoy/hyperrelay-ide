"""The key vault's storage backends: Windows Credential Manager, one DPAPI file per key, and memory for this run.

Split out of server/key_vault.py (keymove part a fix round 1, F4); only that module uses them, and it loads this file
beside itself (by file path when it was itself loaded by path). Guide:
docs/Master-Project-Guide/rebuild/architecture/key-vault.md.

A backend has ``name``, ``where`` (the words for the person), ``available()``, ``write(target, blob)``,
``read(target)`` (bytes, or None when there is none) and ``delete(target)`` (True; False when there was none; raises
``_Refused`` when it will not). A blob carries a key value: nothing here prints, logs or formats one, and every
refusal is words only. Standard library and ctypes only, no server imports.
"""
from __future__ import annotations

import base64
import contextlib
import ctypes
import hashlib
import os
import sys
import time
import uuid
from ctypes import wintypes   # defined on every OS; only called on Windows

MAGIC = "CCRELAY-DPAPI-v1"            # tools/cc-relay/lib/keyvault.py's armour line
TARGET_PREFIX = "HyperRelay"
TEST_TARGET_PREFIX = "HyperRelay-test"   # the only other name Credential Manager is touched under
CRED_BLOB_LIMIT = 5 * 512             # CRED_MAX_CREDENTIAL_BLOB_SIZE

CREDMAN_WORDS = "Locked in Windows Credential Manager -- only your Windows sign-in can open it"
FILE_WORDS = "Locked in an encrypted file in your app-data folder"
RUN_ONLY_WORDS = "Not available on this system yet; this key is kept for this run only"


class _Refused(Exception):
    """A backend will not take or give this entry; words only, never a value."""


class _Unreadable(_Refused):
    """The entry is there but cannot be read right now (another program holds it open): not damaged."""


_READ_TRIES, _READ_PAUSE = 40, 0.025   # a virus scanner holding a file open: wait up to a second


_RUN_ONLY = {}                      # any other OS: the keys of this run


# -- Windows Credential Manager ---------------------------------------------
_CRED_TYPE_GENERIC, _CRED_PERSIST_LOCAL_MACHINE, _ERROR_NOT_FOUND = 1, 2, 1168
_DWORD, _WSTR = wintypes.DWORD, wintypes.LPWSTR


class _CREDENTIALW(ctypes.Structure):
    _fields_ = [("Flags", _DWORD), ("Type", _DWORD), ("TargetName", _WSTR), ("Comment", _WSTR),
                ("LastWritten", wintypes.FILETIME), ("CredentialBlobSize", _DWORD),
                ("CredentialBlob", ctypes.POINTER(ctypes.c_ubyte)), ("Persist", _DWORD),
                ("AttributeCount", _DWORD), ("Attributes", ctypes.c_void_p), ("TargetAlias", _WSTR),
                ("UserName", _WSTR)]


_PCRED = ctypes.POINTER(_CREDENTIALW)
_API = {}


def _credman_api():
    """advapi32's credential calls, or None where they do not exist."""
    if "credman" not in _API:
        _API["credman"] = None
        with contextlib.suppress(OSError, AttributeError):
            if sys.platform == "win32":
                api = ctypes.WinDLL("advapi32", use_last_error=True)
                for fn, args in ((api.CredWriteW, [_PCRED, _DWORD]),
                                 (api.CredReadW, [wintypes.LPCWSTR, _DWORD, _DWORD, ctypes.POINTER(_PCRED)]),
                                 (api.CredDeleteW, [wintypes.LPCWSTR, _DWORD, _DWORD])):
                    fn.argtypes, fn.restype = args, wintypes.BOOL
                api.CredFree.argtypes = [ctypes.c_void_p]
                _API["credman"] = api
    return _API["credman"]


def _check_target(target):
    if not target.startswith((TARGET_PREFIX + ":", TEST_TARGET_PREFIX + ":")):
        raise _Refused("not a HyperRelay credential name")


class _CredentialManager:
    """Generic credentials for this Windows user on this PC (persist LOCAL_MACHINE, never roaming). Touches only
    names under ``HyperRelay:`` and ``HyperRelay-test:``, one by one: it never enumerates the store."""

    name, where = "credential-manager", CREDMAN_WORDS
    available = staticmethod(lambda: _credman_api() is not None)

    @staticmethod
    def _api(target):
        _check_target(target)
        api = _credman_api()
        if api is None:
            raise _Refused("Credential Manager is not on this system")
        return api

    def write(self, target, blob):
        api = self._api(target)
        if not blob or len(blob) > CRED_BLOB_LIMIT:
            raise _Refused("over the Credential Manager size limit")
        buf = (ctypes.c_ubyte * len(blob)).from_buffer_copy(blob)
        cred = _CREDENTIALW(Type=_CRED_TYPE_GENERIC, TargetName=target, CredentialBlobSize=len(blob),
                            CredentialBlob=ctypes.cast(buf, ctypes.POINTER(ctypes.c_ubyte)),
                            Persist=_CRED_PERSIST_LOCAL_MACHINE, UserName=TARGET_PREFIX)
        try:
            ok = api.CredWriteW(ctypes.byref(cred), 0)
        finally:
            ctypes.memset(buf, 0, len(blob))
        if not ok:
            raise _Refused("Credential Manager refused the write (error %d)" % ctypes.get_last_error())

    def read(self, target):
        api, found = self._api(target), _PCRED()
        if not api.CredReadW(target, _CRED_TYPE_GENERIC, 0, ctypes.byref(found)):
            err = ctypes.get_last_error()
            if err == _ERROR_NOT_FOUND:
                return None
            raise _Refused("Credential Manager refused the read (error %d)" % err)
        cred = found.contents
        try:
            return ctypes.string_at(cred.CredentialBlob, cred.CredentialBlobSize)
        finally:   # zero the copy Windows handed back before it is freed
            if cred.CredentialBlobSize and cred.CredentialBlob:
                ctypes.memset(ctypes.cast(cred.CredentialBlob, ctypes.c_void_p), 0, cred.CredentialBlobSize)
            api.CredFree(found)

    def delete(self, target):
        if self._api(target).CredDeleteW(target, _CRED_TYPE_GENERIC, 0):
            return True
        if ctypes.get_last_error() == _ERROR_NOT_FOUND:
            return False
        raise _Refused("Credential Manager refused the delete")


# -- Windows DPAPI, one file per key ---------------------------------------
class _BLOB(ctypes.Structure):
    _fields_ = [("cbData", _DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]


# The unprotect errors that mean the bytes themselves are bad, every time: ERROR_INVALID_DATA (13, a real blob cut or
# changed) and ERROR_INVALID_PARAMETER (87, bytes that are no DPAPI blob at all) -- probed 2026-11-22. Any other
# failure (the profile's master key out of reach, ...) may pass, so it is "try again", never damage.
_DPAPI_BAD_BYTES = frozenset((13, 87))


def _dpapi(protect, data):
    if sys.platform != "win32":
        raise _Refused("DPAPI is Windows-only")
    crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    fn = crypt32.CryptProtectData if protect else crypt32.CryptUnprotectData
    buf = ctypes.create_string_buffer(data, len(data))
    src, out = _BLOB(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char))), _BLOB()
    try:   # flag 1: CRYPTPROTECT_UI_FORBIDDEN -- never a prompt
        ok = fn(ctypes.byref(src), None, None, None, None, 1, ctypes.byref(out))
    finally:
        ctypes.memset(buf, 0, len(data))
    if not ok:
        err = ctypes.get_last_error()
        if protect or err in _DPAPI_BAD_BYTES:
            raise _Refused("DPAPI refused (error %d)" % err)
        raise _Unreadable("DPAPI could not open it right now (error %d)" % err)   # not known to be damage
    try:
        return ctypes.string_at(out.pbData, out.cbData)
    finally:   # zero the output (the plain key, when unprotecting) before it is freed
        if out.cbData and out.pbData:
            ctypes.memset(ctypes.cast(out.pbData, ctypes.c_void_p), 0, out.cbData)
        ctypes.WinDLL("kernel32").LocalFree(ctypes.cast(out.pbData, ctypes.c_void_p))


def _atomic_write(path, data):
    """Write beside, then replace: the old file stays whole until the new one is."""
    tmp = "%s.%d.%s.tmp" % (path, os.getpid(), uuid.uuid4().hex[:8])
    try:
        with open(tmp, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        for attempt in range(40):   # a reader holding the old file open on Windows
            try:
                return os.replace(tmp, path)
            except PermissionError:
                if attempt == 39:
                    raise
            time.sleep(0.025)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


class _DpapiFile:
    """One DPAPI file per key, named by a hash of its target: a copy or zip of the folder shows no value or name."""

    name, where = "dpapi-file", FILE_WORDS

    def __init__(self, folder):
        self.folder = folder

    available = staticmethod(lambda: sys.platform == "win32")

    def _path(self, target):
        return os.path.join(self.folder, hashlib.sha256(target.encode("utf-8")).hexdigest()[:40] + ".enc")

    def write(self, target, blob):
        _write_sealed(self._path(target), blob)

    def read(self, target):
        return _read_sealed(self._path(target))

    def delete(self, target):
        try:
            os.remove(self._path(target))
        except FileNotFoundError:
            return False
        except PermissionError:
            raise _Unreadable("held open by another program") from None
        return True


def _write_sealed(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    armour = "%s\n%s\n" % (MAGIC, base64.b64encode(_dpapi(True, data)).decode("ascii"))
    _atomic_write(path, armour.encode("ascii"))


def _read_sealed(path):
    """A sealed file's bytes, None when there is none; _Unreadable when it is held open or the disk will not give
    it; _Refused when it is not one or will not open."""
    for attempt in range(max(1, _READ_TRIES)):
        try:
            with open(path, "r", encoding="ascii") as handle:
                lines = [line.strip() for line in handle.read().splitlines() if line.strip()]
            break
        except FileNotFoundError:
            return None
        except PermissionError:
            if attempt >= max(1, _READ_TRIES) - 1:
                raise _Unreadable("held open by another program") from None
        except UnicodeDecodeError:
            raise _Refused("not a vault file") from None
        except OSError:
            raise _Unreadable("the disk would not give it") from None
        time.sleep(_READ_PAUSE)
    if not lines or lines[0] != MAGIC:
        raise _Refused("not a vault file")
    try:
        return _dpapi(False, base64.b64decode("".join(lines[1:]), validate=True))
    except ValueError:
        raise _Refused("not a vault file")


# -- any other OS: this run only -------------------------------------------
class _RunOnly:
    """No system vault here: the key lives in this process and dies with it."""

    name, where = "run-only", RUN_ONLY_WORDS
    available = staticmethod(lambda: True)
    write = staticmethod(lambda target, blob: _RUN_ONLY.__setitem__(target, bytes(blob)))
    read = staticmethod(lambda target: _RUN_ONLY.get(target))
    delete = staticmethod(lambda target: _RUN_ONLY.pop(target, None) is not None)
