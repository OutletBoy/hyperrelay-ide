"""keymove part a: the key vault (V1) and its use-not-see wall (V2).

Plan: docs/PLANS/key-wallet/2026-11-21-keymove-keys-live-in-the-windows-vault-and-are-used-never-seen.md
Every value here is a random token made by the test. Every test runs on the
fake backend below and/or a DPAPI file backend in a temporary folder; ONE
Windows-only test touches the real Credential Manager, on one entry named
``HyperRelay-test:<random>`` that it removes in a ``finally``.
"""
from __future__ import annotations

import copy
import gc
import importlib.util
import json
import logging
import os
import pickle
import secrets
import subprocess
import sys
import threading
import traceback
import weakref
from pathlib import Path

import pytest

from server import key_vault as kv

ROOT = Path(__file__).resolve().parents[1]
WIN = sys.platform == "win32"
VAULT_FILES = (ROOT / "server" / "key_vault.py", ROOT / "server" / "key_vault_backends.py")
needs_dpapi = pytest.mark.skipif(not WIN, reason="DPAPI is Windows-only")


def _value(prefix="sk-test-"):
    return prefix + secrets.token_urlsafe(32)


class FakeBackend:
    """The backend protocol in memory: write / read / delete / targets.

    ``limit`` stands in for Credential Manager's blob limit, ``case_blind``
    for its case-insensitive target names, ``fail_writes`` for a refusal."""

    name = "fake"

    def __init__(self, where=kv.CREDMAN_WORDS, limit=None, available=True,
                 case_blind=False, fail_writes=False, fail_deletes=False):
        self.where, self.limit, self._available = where, limit, available
        self.case_blind, self.fail_writes, self.fail_deletes = case_blind, fail_writes, fail_deletes
        self.store = {}

    def _k(self, target):
        return target.lower() if self.case_blind else target

    def available(self):
        return self._available

    def write(self, target, blob):
        if self.fail_writes:
            raise OSError("fake write refused")
        if self.limit is not None and len(blob) > self.limit:
            raise kv._Refused("over the fake size limit")
        self.store[self._k(target)] = (target, bytes(blob))

    def read(self, target):
        hit = self.store.get(self._k(target))
        return hit[1] if hit else None

    def delete(self, target):
        if self.fail_deletes:
            raise kv._Refused("fake delete refused")
        return self.store.pop(self._k(target), None) is not None


@pytest.fixture
def folder(tmp_path):
    return str(tmp_path / "appdata" / "HyperRelay" / "vault")


@pytest.fixture
def fake():
    return FakeBackend()


@pytest.fixture
def vault(fake):
    return kv.Vault("proj", backends=[fake])


@pytest.fixture(autouse=True)
def _no_default_vault(monkeypatch):
    monkeypatch.setattr(kv, "_DEFAULT", None)


# ---------------------------------------------------------------- V1 ----

@needs_dpapi
def test_vault_falls_back_to_dpapi_file(folder, monkeypatch):
    v = kv.Vault("proj", backends=[FakeBackend(available=False), kv._DpapiFile(folder)], folder=folder)
    val = _value()
    info = v.put("anthropic-main", val, provider="anthropic")
    assert info["stored_in"] == "dpapi-file" and info["where"] == kv.FILE_WORDS
    assert v.header_for(info["ref"], header="x-api-key", prefix="")["x-api-key"] == val
    # the real default chain with Credential Manager missing: the file backend only
    monkeypatch.setattr(kv, "_credman_api", lambda: None)
    chain = kv.default_backends(folder)
    assert [b.name for b in chain] == ["dpapi-file"]


@needs_dpapi
def test_vault_corrupt_file_names_ref(folder):
    fb = kv._DpapiFile(folder)
    v = kv.Vault("proj", backends=[fb], folder=folder)
    val = _value()
    ref = v.put("k1", val)["ref"]
    path = fb._path(v._target(ref))
    for junk in (kv.MAGIC + "\nAAAAbm90IGEgcmVhbCBibG9i\n", "not a vault file at all\n"):
        Path(path).write_text(junk, encoding="ascii")
        with pytest.raises(kv.VaultError) as err:
            v.header_for(ref)
        assert ref in str(err.value) and "damaged" in str(err.value)
        assert val not in str(err.value)


def test_vault_refuses_empty_value(vault, fake):
    for bad in ("", "   ", "\n\t", None, 12345):
        with pytest.raises(kv.VaultError) as err:
            vault.put("k", bad)
        assert "key" in str(err.value).lower()
    assert fake.store == {}


@needs_dpapi
def test_vault_oversize_uses_file(folder):
    cm = FakeBackend(limit=kv.CRED_BLOB_LIMIT)
    v = kv.Vault("proj", backends=[cm, kv._DpapiFile(folder)], folder=folder)
    small, big = _value(), _value() + "x" * 4000
    assert v.put("small", small)["stored_in"] == "fake"
    info = v.put("big", big)
    assert info["stored_in"] == "dpapi-file" and info["where"] == kv.FILE_WORDS
    assert v.child_env({"BIG": info["ref"]}, base={})["BIG"] == big
    # a key that grows past the limit moves to the file and leaves no stale copy
    v.put("small", big)
    assert cm.read(v._target(v.ref_for("small"))) is None
    assert v.describe(v.ref_for("small"))["stored_in"] == "dpapi-file"


def test_vault_odd_ref_round_trips(vault):
    for name in ("a:b/c", "spaced name", "100%", "*", "\\u00dcn\\u00efc\\u00f6d\\u00e9-\\u952e".encode().decode("unicode_escape"), "Anthropic.MAIN_2", "x" * kv.MAX_NAME):
        val = _value()
        ref = vault.put(name, val)["ref"]
        assert vault.describe(ref)["key_id"] == name
        assert vault.header_for(ref)["Authorization"] == "Bearer " + val
        target = vault._target(ref)
        assert target.count(":") == 2 and "*" not in target and "/" not in target


def test_vault_rewrite_replaces(vault, fake):
    first, second = _value(), _value()
    ref = vault.put("k", first)["ref"]
    assert vault.put("k", second)["ref"] == ref
    assert len(fake.store) == 1
    assert vault.header_for(ref)["Authorization"] == "Bearer " + second
    assert [i["ref"] for i in vault.list_keys()] == [ref]


_WRITER = r'''
import importlib.util, sys
spec = importlib.util.spec_from_file_location("kv_writer", sys.argv[1])
kv = importlib.util.module_from_spec(spec); spec.loader.exec_module(kv)
folder, tag, n = sys.argv[2], sys.argv[3], int(sys.argv[4])
v = kv.Vault("proj", backends=[kv._DpapiFile(folder)], folder=folder)
for i in range(n):
    v.put("%s-%d" % (tag, i), "sk-%s-%d-%s" % (tag, i, "v" * 30))
for i in range(0, n, 2):
    v.remove(v.ref_for("%s-%d" % (tag, i)))
'''


@needs_dpapi
def test_vault_file_lock_two_writers(folder, tmp_path):
    script = tmp_path / "writer.py"
    script.write_text(_WRITER, encoding="utf-8")
    n = 12
    procs = [subprocess.Popen([sys.executable, str(script), str(ROOT / "server" / "key_vault.py"), folder, tag, str(n)])
             for tag in ("a", "b")]
    assert [p.wait(timeout=120) for p in procs] == [0, 0]
    v = kv.Vault("proj", backends=[kv._DpapiFile(folder)], folder=folder)
    kept = sorted(i["key_id"] for i in v.list_keys())
    assert kept == sorted("%s-%d" % (t, i) for t in "ab" for i in range(1, n, 2))
    for t in "ab":   # every removal was recorded: no tombstone lost to the other writer
        for i in range(0, n, 2):
            with pytest.raises(kv.VaultError) as err:
                v.header_for(v.ref_for("%s-%d" % (t, i)))
            assert kv.REMOVED_WORDS in str(err.value)


@needs_dpapi
def test_vault_write_is_atomic(folder, monkeypatch):
    old, new = _value(), _value()
    failing = FakeBackend()
    v = kv.Vault("proj", backends=[failing])
    ref = v.put("k", old)["ref"]
    failing.fail_writes = True
    with pytest.raises(kv.VaultError):
        v.put("k", new)
    assert v.header_for(ref)["Authorization"] == "Bearer " + old
    # the file backend: a replace that fails leaves the old file and no temp file
    fv = kv.Vault("proj", backends=[kv._DpapiFile(folder)], folder=folder)
    fref = fv.put("k", old)["ref"]

    def boom(*a, **k):
        raise OSError("disk full")
    monkeypatch.setattr(kv.os, "replace", boom)
    with pytest.raises(kv.VaultError) as err:
        fv.put("k", new)
    assert new not in str(err.value)
    monkeypatch.undo()
    assert fv.header_for(fref)["Authorization"] == "Bearer " + old
    assert not [p for p in os.listdir(folder) if p.endswith(".tmp")]


@needs_dpapi
def test_vault_where_words(folder):
    v = kv.Vault("proj", backends=[FakeBackend(limit=kv.CRED_BLOB_LIMIT), kv._DpapiFile(folder)], folder=folder)
    a = v.put("a", _value())["ref"]
    b = v.put("b", _value() + "y" * 3000)["ref"]
    assert v.where(a) == "Locked in Windows Credential Manager -- only your Windows sign-in can open it"
    assert v.where(b) == "Locked in an encrypted file in your app-data folder"
    assert kv._CredentialManager.where == kv.CREDMAN_WORDS and kv._DpapiFile.where == kv.FILE_WORDS


def test_vault_other_os_words(monkeypatch):
    chain = kv.default_backends("/home/someone/.local/share/HyperRelay/vault", platform="linux")
    assert [b.name for b in chain] == ["run-only"]
    v = kv.Vault("proj-other-os", backends=chain)
    assert v.available is False
    info = v.put("k", _value())
    assert info["where"] == kv.RUN_ONLY_WORDS
    assert "not available on this system yet" in info["where"].lower()
    assert "kept for this run only" in info["where"]
    v.remove(info["ref"])


@pytest.mark.skipif(not WIN, reason="Windows Credential Manager")
def test_credential_manager_round_trip(monkeypatch):
    cm = kv._CredentialManager()
    assert cm.available()
    target = "HyperRelay-test:" + secrets.token_hex(12)
    val = _value()
    blob = kv._pack(target, val, "test")
    real, sizes = kv._backends.ctypes.memset, []
    try:
        cm.write(target, blob)
        monkeypatch.setattr(kv._backends.ctypes, "memset",
                            lambda dst, c, n: sizes.append((c, n)) or real(dst, c, n))
        back = kv._unpack(cm.read(target))
        monkeypatch.undo()
        assert kv.fingerprint(back["key"]) == kv.fingerprint(val)
        assert (0, len(blob)) in sizes   # the read copy is zeroed before CredFree
    finally:
        monkeypatch.undo()
        cm.delete(target)
    assert cm.read(target) is None   # proof it removed its own entry
    with pytest.raises(kv._Refused):   # never touches an entry outside HyperRelay's names
        cm.read("SomeOtherApp:" + secrets.token_hex(4))


# ---------------------------------------------------------------- V2 ----

def test_use_unknown_ref_names_it(vault):
    ref = vault.ref_for("never-added")
    with pytest.raises(kv.VaultError) as err:
        vault.header_for(ref, provider="Anthropic")
    assert ref in str(err.value) and "Anthropic" in str(err.value)
    for bad in ("garbage", "vault:proj", "vault:proj/", "vault:/k", " vault:proj/k", "vault:proj/k/x",
                "vault:proj/K", "vault:proj/%61", "vault:proj/%4a", 'vault:"proj"/k', None):
        with pytest.raises(kv.VaultError) as err:
            vault.header_for(bad, provider="OpenAI")
        assert "not a vault key reference" in str(err.value) and "OpenAI" in str(err.value)


def test_use_other_project_refused(fake):
    a, b = kv.Vault("proj-a", backends=[fake]), kv.Vault("proj-b", backends=[fake])
    ref = a.put("shared-name", _value())["ref"]
    with pytest.raises(kv.VaultError) as err:
        b.header_for(ref)
    assert "another project" in str(err.value) and ref in str(err.value)
    with pytest.raises(kv.VaultError):
        b.child_env({"K": ref}, base={})


def test_use_deleted_key_words(vault):
    ref = vault.put("k", _value())["ref"]
    assert vault.remove(ref) is True
    for call in (lambda: vault.header_for(ref), lambda: vault.child_env({"K": ref}, base={}),
                 lambda: vault.describe(ref)):
        with pytest.raises(kv.VaultError) as err:
            call()
        assert kv.REMOVED_WORDS in str(err.value)
        assert "this key was removed; add it again" in str(err.value).lower()
    assert vault.remove(ref) is False
    vault.put("k", _value())   # added again: usable again
    assert vault.header_for(ref)


def test_use_two_calls(vault):
    vals = {name: _value() for name in ("one", "two")}
    refs = {name: vault.put(name, val)["ref"] for name, val in vals.items()}
    got, errs = {}, []

    def call(name):
        try:
            for _ in range(200):
                h = vault.header_for(refs[name], header="x-api-key", prefix="")
                got.setdefault(name, set()).add(h["x-api-key"])
        except Exception as exc:  # pragma: no cover - reported below
            errs.append(exc)
    threads = [threading.Thread(target=call, args=(n,)) for n in vals]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert not errs
    assert got == {n: {v} for n, v in vals.items()}
    assert vault.header_for(refs["one"]) is not vault.header_for(refs["one"])


def test_use_header_not_retained(vault, caplog):
    val = _value()
    ref = vault.put("k", val)["ref"]
    caplog.set_level(logging.DEBUG)

    def failing_call(headers):
        raise ConnectionError("provider unreachable")
    h = vault.header_for(ref)
    probe = weakref.ref(h)
    with pytest.raises(ConnectionError):
        failing_call(h)
    del h
    gc.collect()
    assert probe() is None
    assert val not in repr(vars(vault)) and val not in caplog.text


def _all_text(obj):
    return "%r|%s|%s|%s" % (obj, obj, "{}".format(obj), "%s" % (obj,))


def test_no_value_in_any_output(vault, capsys, caplog):
    caplog.set_level(logging.DEBUG)
    val = _value()
    info = vault.put("k", val, provider="openai")
    ref = info["ref"]
    outputs = [info, vault.describe(ref), vault.list_keys(), vault.where(ref), vault, vault.ref_for("k")]
    h = vault.header_for(ref)
    e = vault.child_env({"OPENAI_API_KEY": ref}, base={"PATH": "x"})
    outputs += [h, e, h.copy(), e.copy(), copy.copy(h), copy.deepcopy(e)]
    for out in outputs:
        assert val not in _all_text(out)
    assert type(h.copy()) is type(h) and type(copy.copy(e)) is type(e)
    for secret_bearing in (h, e):
        with pytest.raises(TypeError):
            pickle.dumps(secret_bearing)
    # a value handed in where a ref belongs is never echoed back
    with pytest.raises(kv.VaultError) as err:
        vault.header_for(val)
    assert val not in str(err.value)
    assert kv.fingerprint(val) in str(err.value)
    vault.remove(ref)
    captured = capsys.readouterr()
    assert val not in captured.out + captured.err + caplog.text


def _plant(vault, backend, key_id, raw):
    """An entry written past ``put`` (an older module, another tool): the use-time checks still hold."""
    target = vault._target(vault.ref_for(key_id))
    backend.write(target, kv._pack(target, raw, "", 1))
    return vault.ref_for(key_id)


def test_exception_text_holds_no_value(vault, fake):
    val = _value()
    bad = "sk-" + secrets.token_urlsafe(20) + "\r\nX-Evil: 1"
    nul = "sk-" + "z" * 30 + "\x00"
    ref = vault.put("ok", val)["ref"]
    broken = kv.Vault("proj", backends=[FakeBackend(fail_writes=True)])
    cases = [(lambda: vault.header_for(_plant(vault, fake, "bad", bad)), bad),
             (lambda: vault.child_env({"K": _plant(vault, fake, "nul", nul)}, base={}), "z" * 30),
             (lambda: vault.put("bad-put", bad), bad),
             (lambda: vault.put("nul-put", nul), "z" * 30),
             (lambda: broken.put("k", val), val),
             (lambda: vault.header_for(ref, header="bad header"), val),
             (lambda: vault.header_for(ref, extra={"X-Other": "a\nb"}), val)]
    for call, secret in cases:
        with pytest.raises(kv.VaultError) as err:
            call()
        exc = err.value
        text = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
        assert secret not in text and secret not in repr(exc.args)
        assert exc.__context__ is None and exc.__cause__ is None
        tb = exc.__traceback__   # the vault's own frames (both files): no local holds the value
        mine = {os.path.normcase(str(p)) for p in VAULT_FILES} | {os.path.normcase(kv.__file__)}
        while tb is not None:
            if os.path.normcase(tb.tb_frame.f_code.co_filename) in mine:
                assert secret not in repr(tb.tb_frame.f_locals), tb.tb_frame.f_code.co_name
            tb = tb.tb_next
        assert "key_vault" in text   # the walk saw the vault's frames


# ------------------------------------------------- the input-spelling keys ----

def test_vault_folder_is_absolute_and_cwd_proof(tmp_path, monkeypatch):
    with pytest.raises(kv.VaultError) as err:
        kv.Vault("p", folder="relative/vault")
    assert "full path" in str(err.value)
    v = kv.Vault("p", backends=[FakeBackend()], folder=str(tmp_path / "a" / ".." / "vault"))
    assert v.folder == os.path.realpath(str(tmp_path / "vault"))
    monkeypatch.chdir(tmp_path / "..")
    assert v.folder == os.path.realpath(str(tmp_path / "vault"))
    monkeypatch.setenv("HYPERRELAY_VAULT_DIR", str(tmp_path / "set"))
    assert kv.default_folder() == str(tmp_path / "set")
    monkeypatch.delenv("HYPERRELAY_VAULT_DIR")
    monkeypatch.delenv("LOCALAPPDATA", raising=False)
    assert kv.default_folder().endswith(os.path.join("AppData", "Local", "HyperRelay", "vault"))


def test_vault_folder_refuses_network_and_device_paths(monkeypatch, tmp_path):
    for bad in (r"\\server\share\vault", "//server/share/vault", r"\\?\C:\vault", r"\\.\PhysicalDrive0"):
        with pytest.raises(kv.VaultError) as err:
            kv.Vault("p", backends=[FakeBackend()], folder=bad)
        assert "on this PC" in str(err.value)
    monkeypatch.setattr(kv, "_drive_is_remote", lambda path: True)
    with pytest.raises(kv.VaultError):
        kv.Vault("p", backends=[FakeBackend()], folder=str(tmp_path / "v"))


def test_vault_folder_setting_not_expanded(tmp_path):
    for bad in ("%LOCALAPPDATA%\\HyperRelay", str(tmp_path) + "\\%USERNAME%\\v", "$HOME/vault",
                str(tmp_path) + "/${X}/v", "~/vault"):
        with pytest.raises(kv.VaultError):
            kv.Vault("p", backends=[FakeBackend()], folder=bad)


def test_vault_folder_not_in_project_or_ancestor(tmp_path):
    project = tmp_path / "project"
    for bad in (project, project / "relay" / "vault", tmp_path):
        with pytest.raises(kv.VaultError) as err:
            kv.Vault("p", backends=[FakeBackend()], folder=str(bad), project_root=str(project))
        assert "project folder" in str(err.value)
    kv.Vault("p", backends=[FakeBackend()], folder=str(tmp_path / "elsewhere"), project_root=str(project))


def test_value_with_shell_text_is_inert(vault):
    val = "sk-`whoami`$(id)%PATH%${HOME};&|<>'\"!^" + secrets.token_hex(8)
    ref = vault.put("shell", val)["ref"]
    assert vault.child_env({"K": ref}, base={})["K"] == val
    assert vault.header_for(ref, prefix="")["Authorization"] == val


def test_child_env_refuses_bad_names(vault):
    ref = vault.put("k", _value())["ref"]
    for bad in ({"": ref}, {"A=B": ref}, {"1X": ref}, {"A B": ref}, {}, {"X\x00": ref}):
        with pytest.raises(kv.VaultError):
            vault.child_env(bad, base={})
    if WIN:
        with pytest.raises(kv.VaultError):
            vault.child_env({"KEY": ref, "key": ref}, base={})


@pytest.mark.skipif(not WIN, reason="Windows environment names are case-blind")
def test_child_env_replaces_case_variant(vault):
    val = _value()
    ref = vault.put("k", val)["ref"]
    env = vault.child_env({"GEMINI_API_KEY": ref}, base={"gemini_api_key": "stale", "Path": "p"})
    assert env["GEMINI_API_KEY"] == val and "gemini_api_key" not in env and env["Path"] == "p"


def test_ref_case_distinct_in_case_blind_store():
    blind = FakeBackend(case_blind=True)
    v = kv.Vault("proj", backends=[blind])
    upper, lower = _value(), _value()
    r1 = v.put("Main", upper)["ref"]
    r2 = v.put("main", lower)["ref"]
    assert r1 != r2 and len(blind.store) == 2
    assert v.header_for(r1)["Authorization"].endswith(upper)
    assert v.header_for(r2)["Authorization"].endswith(lower)


def test_ref_unicode_spellings_one_key(vault):
    composed, decomposed = "caf\u00e9", "cafe\u0301"
    val = _value()
    r1 = vault.put(composed, val)["ref"]
    assert vault.ref_for(decomposed) == r1
    for bad in (" lead", "trail ", "line\nbreak", "tab\tname", ""):
        with pytest.raises(kv.VaultError):
            vault.put(bad, _value())


def test_ref_parse_rejects_malformed():
    assert kv.parse_ref("vault:proj/key-1") == ("proj", "key-1")
    assert kv.parse_ref("vault:proj/%2A") == ("proj", "*")
    for bad in ("vault:proj/key-1 ", "VAULT:proj/k", "vault:proj//k", "vault:a/b/c", "vault:pr%2/k",
                "vault:proj/%2a", "'vault:proj/k'", "vault:proj/k\n", "vault:proj/%E9", 42):
        with pytest.raises(kv.VaultError):
            kv.parse_ref(bad)


def test_vault_refuses_huge_value(vault):
    with pytest.raises(kv.VaultError) as err:
        vault.put("k", "s" * (kv.MAX_VALUE + 1))
    assert "longer than" in str(err.value)
    vault.put("k", "s" * kv.MAX_VALUE)


def test_vault_lock_timeout_fails_closed(tmp_path):
    folder = str(tmp_path / "v")
    fake = FakeBackend()
    v = kv.Vault("proj", backends=[fake], folder=folder, lock_timeout=0.2)
    with kv._folder_lock(folder, 1.0):
        with pytest.raises(kv.VaultError) as err:
            v.put("k", _value())
    assert "busy" in str(err.value)
    assert fake.store == {}
    v.put("k", _value())


@needs_dpapi
def test_file_backend_holds_ciphertext_only(folder):
    v = kv.Vault("proj", backends=[kv._DpapiFile(folder)], folder=folder)
    val = _value()
    v.put("named-key", val, provider="anthropic")
    blobs = b"".join(p.read_bytes() for p in Path(folder).iterdir() if p.is_file())
    for plain in (val, "named-key", "anthropic", kv.fingerprint(val)):
        assert plain.encode() not in blobs
    # lib/keyvault.py's format: the loop's reader opens it unchanged
    spec = importlib.util.spec_from_file_location("lib_keyvault_probe", ROOT / "tools" / "cc-relay" / "lib" / "keyvault.py")
    lib = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(lib)
    enc = [p for p in Path(folder).iterdir() if p.suffix == ".enc" and p.name != "names.enc"]
    assert len(enc) == 1 and json.loads(lib.unprotect(enc[0].read_text("ascii")))["key"] == val
    assert "HyperRelay:proj:named-key" in lib.unprotect((Path(folder) / "names.enc").read_text("ascii"))


@needs_dpapi
def test_list_is_project_scoped_exactly(folder):
    fake = FakeBackend()
    vaults = {p: kv.Vault(p, backends=[fake], folder=folder) for p in ("a", "ab", "*")}
    for v in vaults.values():
        v.put("k", _value())
    assert [i["ref"] for i in vaults["a"].list_keys()] == ["vault:a/k"]
    assert [i["ref"] for i in vaults["ab"].list_keys()] == ["vault:ab/k"]
    assert [i["ref"] for i in vaults["*"].list_keys()] == ["vault:%2A/k"]


def test_credman_never_enumerates():
    src = "".join(p.read_text(encoding="utf-8") for p in VAULT_FILES)
    assert "CredEnumerate" not in src and not hasattr(kv._CredentialManager, "targets")
    for bad in ("HyperRelay*", "Other:proj:k", "hyperrelay:proj:k", ""):
        with pytest.raises(kv._Refused):
            kv._check_target(bad)


@needs_dpapi
def test_both_backends_newest_wins(folder):
    cm, fb = FakeBackend(), kv._DpapiFile(folder)
    v = kv.Vault("proj", backends=[cm, fb], folder=folder)
    old, new = _value(), _value()
    target = v._target(v.ref_for("k"))
    cm.write(target, kv._pack(target, old, ""))   # a move that crashed before the stale copy went
    fb.write(target, kv._pack(target, new, ""))
    assert v.header_for(v.ref_for("k"))["Authorization"] == "Bearer " + new


# ---------------------------------------------------------- the module ----

def test_fingerprint_preview_match_api_key_store():
    from server import api_key_store
    for val in (_value("sk-ant-api03-"), _value("AIza"), _value("nope"), "short", "x" * 19):
        assert kv.fingerprint(val) == api_key_store.fingerprint(val)
        assert kv.preview(val) == api_key_store.preview(val)


def test_public_surface_has_no_get():
    public_v = {n for n in dir(kv.Vault) if not n.startswith("_")}
    assert public_v == {"put", "describe", "list_keys", "where", "remove", "ref_for", "header_for",
                        "child_env", "folder", "project_id", "available"}
    public_m = {n for n in dir(kv) if not n.startswith("_") and callable(getattr(kv, n))
                and getattr(getattr(kv, n), "__module__", None) == kv.__name__}
    assert public_m == {"Vault", "VaultError", "configure", "default_vault", "default_backends",
                        "default_folder", "default_project_id", "header_for", "child_env",
                        "fingerprint", "preview", "parse_ref"}


def test_module_level_calls_use_the_configured_vault(fake):
    v = kv.configure("proj", backends=[fake])
    assert kv.default_vault() is v
    val = _value()
    ref = v.put("k", val)["ref"]
    assert kv.header_for(ref)["Authorization"] == "Bearer " + val
    assert kv.child_env({"K": ref}, base={})["K"] == val


def test_loads_by_file_path_without_server_package():
    for path in VAULT_FILES:
        src = path.read_text(encoding="utf-8")
        assert "from server" not in src and "import server" not in src, path.name
    code = ("import importlib.util, sys; sys.path[:] = [p for p in sys.path if p not in ('', %r)]; "
            "s = importlib.util.spec_from_file_location('kvp', %r); m = importlib.util.module_from_spec(s); "
            "s.loader.exec_module(m); print(m.Vault.__name__, m._DpapiFile.__module__, "
            "m._Refused is sys.modules['kvp_backends']._Refused)") % (str(ROOT), str(VAULT_FILES[0]))
    out = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True, timeout=60,
                         cwd=str(ROOT.parent))
    assert out.returncode == 0 and out.stdout.strip() == "Vault kvp_backends True", out.stderr[-400:]
    # imported as the package's module, the backends are the package's own sibling module
    assert kv._backends.__name__ == "server.key_vault_backends"


# ------------------------------------------ fix round 1 (F1-F3) ----
# Plan revision 2026-11-21 14:39: a pasted key, the name list, a header in use.

def test_put_trailing_newline_trimmed(vault):
    val = _value()
    info = vault.put("k", "  " + val + "\r\n \t")
    assert info["fingerprint"] == kv.fingerprint(val) and info["preview"] == kv.preview(val)
    assert vault.header_for(info["ref"])["Authorization"] == "Bearer " + val
    assert vault.child_env({"K": info["ref"]}, base={})["K"] == val


def test_put_inner_newline_refused(vault, fake):
    head, tail = "sk-" + secrets.token_hex(10), secrets.token_hex(10)
    good = _value()
    ref = vault.put("k", good)["ref"]
    for brk in ("\n", "\r\n", "\r", "\x0b", "\x85", "\u2028", "\u2029"):
        with pytest.raises(kv.VaultError) as err:
            vault.put("k", head + brk + tail)
        assert str(err.value) == kv.INNER_BREAK_WORDS
        assert "line break in the middle; paste it again on one line" in str(err.value)
        assert head not in str(err.value) and tail not in str(err.value)
    for odd in ("\x00", "\t", "\ufeff", "\u200b", "\u00ad"):   # NUL, tab, BOM, zero-width space, soft hyphen
        with pytest.raises(kv.VaultError) as err:
            vault.put("k", head + odd + tail)
        assert str(err.value) == kv.INVISIBLE_WORDS and head not in str(err.value)
    with pytest.raises(kv.VaultError):   # one at the edge is not trimmed away either
        vault.put("k", "\ufeff" + head + tail)
    assert len(fake.store) == 1   # nothing stored; the key already there is untouched
    assert vault.header_for(ref)["Authorization"] == "Bearer " + good


def test_put_bad_provider_refused(vault, fake):
    for bad in (123, ["openai"], "x" * (kv.MAX_NAME + 1), "open\nai", "open\u200bai"):
        with pytest.raises(kv.VaultError) as err:
            vault.put("k", _value(), provider=bad)
        assert "provider" in str(err.value).lower()
    assert fake.store == {}
    assert vault.put("a", _value(), provider=None)["provider"] == ""
    assert vault.put("b", _value(), provider="  openai ")["provider"] == "openai"
    assert vault.put("c", _value(), provider="x" * kv.MAX_NAME)["provider"] == "x" * kv.MAX_NAME


def test_put_fingerprint_matches_key_store(vault):
    from server import api_key_store
    val = _value("sk-ant-api03-")
    pasted = val + "\n"
    one = vault.put("pasted", pasted)
    two = vault.put("typed", val)
    assert one["fingerprint"] == two["fingerprint"] == api_key_store.fingerprint(pasted.strip())
    assert one["preview"] == api_key_store.preview(pasted.strip())


def _names(folder):
    return Path(folder) / "names.enc"


@needs_dpapi
def test_index_missing_starts_fresh(folder, fake):
    v = kv.Vault("proj", backends=[fake], folder=folder)
    assert not _names(folder).exists() and v.list_keys() == []
    ref = v.put("k", _value())["ref"]
    assert _names(folder).exists() and [i["ref"] for i in v.list_keys()] == [ref]


@needs_dpapi
def test_index_damaged_never_overwritten(folder, fake):
    v = kv.Vault("proj", backends=[fake], folder=folder)
    a, b = v.put("a", _value())["ref"], v.put("b", _value())["ref"]
    plain_junk = [b"not a vault file at all\n", (kv.MAGIC + "\nAAAAbm90IGEgcmVhbCBibG9i\n").encode("ascii")]
    sealed_junk = [b"sealed-not-json", b"[1, 2]"]   # they open, but are not a name list
    for junk in plain_junk + sealed_junk:
        if junk in sealed_junk:
            kv._write_sealed(str(_names(folder)), junk)
        else:
            _names(folder).write_bytes(junk)
        before = _names(folder).read_bytes()
        for call in (lambda: v.put("c", _value()), lambda: v.remove(a)):
            with pytest.raises(kv.VaultError) as err:
                call()
            assert "The vault's name list could not be read; nothing was changed" in str(err.value)
            aside = sorted(Path(folder).glob("names.damaged-*.enc"))
            assert len(aside) == 1 and aside[0].read_bytes() == before   # kept, byte for byte
            aside[0].unlink()
            _names(folder).write_bytes(before)   # the damage again, for the next call
        assert v._target(v.ref_for("c")) not in fake.store   # nothing was stored
        assert v.header_for(a) and v.header_for(b)   # the keys themselves still work
        with pytest.raises(kv.VaultError) as err:
            v.list_keys()
        assert "could not be read" in str(err.value)
    _names(folder).unlink()   # once set aside, a put starts a new list
    assert v.list_keys() == []


@needs_dpapi
def test_index_unreadable_not_empty(folder, monkeypatch):
    import msvcrt
    fb = kv._DpapiFile(folder)
    v = kv.Vault("proj", backends=[fb], folder=folder)
    a = v.put("a", _value())["ref"]
    monkeypatch.setattr(kv._backends, "_READ_TRIES", 2)
    names, key_file = str(_names(folder)), fb._path(v._target(a))
    before = Path(names).read_bytes()
    for held in (names, key_file):   # a virus scanner holding the file open
        size = os.path.getsize(held)
        fd = os.open(held, os.O_RDWR)
        msvcrt.locking(fd, msvcrt.LK_NBLCK, size)
        try:
            if held == names:
                with pytest.raises(kv.VaultError) as err:
                    v.list_keys()
                assert "could not be read" in str(err.value) and "try again" in str(err.value)
                with pytest.raises(kv.VaultError) as err:
                    v.put("b", _value())
                assert "nothing was changed" in str(err.value) and "try again" in str(err.value)
            else:
                with pytest.raises(kv.VaultError) as err:
                    v.header_for(a)
                assert "try again" in str(err.value) and "damaged" not in str(err.value)
                with pytest.raises(kv.VaultError) as err:   # nor is a delete it blocks a silent False
                    v.remove(a)
                assert "could not be removed" in str(err.value) and "held open" in str(err.value)
        finally:
            os.lseek(fd, 0, 0)
            msvcrt.locking(fd, msvcrt.LK_UNLCK, size)
            os.close(fd)
    assert Path(names).read_bytes() == before and not list(Path(folder).glob("names.damaged-*"))
    assert [i["ref"] for i in v.list_keys()] == [a] and v.header_for(a)


def test_rotation_survives_clock_back(monkeypatch):
    first, second = FakeBackend(), FakeBackend(where=kv.FILE_WORDS)
    v = kv.Vault("proj", backends=[first, second])
    old, new = _value(), _value()
    ref = v.put("k", old)["ref"]
    first.fail_writes = first.fail_deletes = True   # the rotation lands in the second; the stale copy stays
    monkeypatch.setattr(kv.time, "time_ns", lambda: 1)   # the clock went back
    assert v.put("k", new)["where"] == kv.FILE_WORDS
    assert len(first.store) == 1 and len(second.store) == 1
    assert v.header_for(ref)["Authorization"] == "Bearer " + new
    assert v.describe(ref)["fingerprint"] == kv.fingerprint(new)


def test_remove_refused_says_so():
    for n in (1, 2):
        stuck = FakeBackend(fail_deletes=True)
        backends = [stuck] if n == 1 else [FakeBackend(), stuck]
        v = kv.Vault("proj", backends=backends)
        val = _value()
        target = v._target(v.ref_for("k"))
        stuck.store[target] = (target, kv._pack(target, val, "", 1))   # a copy the refusing store holds
        ref = v.ref_for("k")
        with pytest.raises(kv.VaultError) as err:
            v.remove(ref)
        assert "could not be removed" in str(err.value) and "still be stored" in str(err.value)
        assert ref in str(err.value) and val not in str(err.value)
        assert v.header_for(ref)["Authorization"] == "Bearer " + val   # not marked removed
    assert kv.Vault("proj", backends=[FakeBackend()]).remove("vault:proj/none") is False


def test_header_extra_stays_hidden(vault):
    val = _value()
    ref = vault.put("k", val)["ref"]
    h = vault.header_for(ref, header="x-api-key", prefix="",
                         extra={"Content-Type": "application/json", "anthropic-version": "2023-06-01"})
    assert type(h) is kv._Hidden and h["x-api-key"] == val and h["Content-Type"] == "application/json"
    assert val not in _all_text(h) and "x-api-key" in repr(h)
    for bad in ({"X-API-KEY": "other"}, {"bad name": "v"}, {"X-Other": "a\r\nInjected: 1"}, {"X": 1},
                {"A": "1", "a": "2"}, [("Content-Type", "x")], "Content-Type: x"):
        with pytest.raises(kv.VaultError) as err:
            vault.header_for(ref, header="x-api-key", prefix="", extra=bad)
        assert val not in str(err.value) and "Injected" not in str(err.value)


def test_header_or_stays_hidden(vault):
    v1, v2 = _value(), _value()
    h1 = vault.header_for(vault.put("one", v1)["ref"])
    h2 = vault.header_for(vault.put("two", v2)["ref"], header="x-goog-api-key", prefix="")
    for merged in (h1 | {"Accept": "*/*"}, {"Accept": "*/*"} | h1, h1 | h2):
        assert type(merged) is kv._Hidden and merged["Authorization"] == "Bearer " + v1
        assert v1 not in _all_text(merged) and v2 not in _all_text(merged)
    assert (h1 | h2)["x-goog-api-key"] == v2 and "x-goog-api-key" in repr(h1 | h2)
    h3 = h1.copy()
    h3 |= {"Accept": "*/*"}
    assert type(h3) is kv._Hidden and h3["Accept"] == "*/*" and v1 not in _all_text(h3)
    assert "Accept" not in h1   # the original is not changed by a merge
    with pytest.raises(TypeError):
        h1 | 5


def test_guide_warns_spread():
    guide = (ROOT / "docs" / "Master-Project-Guide" / "rebuild" / "architecture" / "key-vault.md").read_text("utf-8")
    guide = " ".join(guide.split())   # the sentence may wrap
    assert "Never spread a header with `{**h}` or copy it with `dict(h)`" in guide
    assert "`extra=`" in guide and "`|`" in guide


@needs_dpapi
def test_native_buffers_zeroed_before_free(monkeypatch):
    real, sizes = kv._backends.ctypes.memset, []

    def recording(dst, c, count):
        sizes.append((c, count))
        return real(dst, c, count)
    plain = b"p" * 37
    sealed = kv._backends._dpapi(True, plain)
    monkeypatch.setattr(kv._backends.ctypes, "memset", recording)
    assert kv._backends._dpapi(False, sealed) == plain
    assert (0, len(plain)) in sizes   # the decrypted copy Windows handed back


class HeldBackend(FakeBackend):
    """A store whose copy is held open by another program."""

    def read(self, target):
        raise kv._Unreadable("held open by another program")


def test_held_copy_never_answered_by_older():
    older, held = FakeBackend(), HeldBackend(where=kv.FILE_WORDS)
    v = kv.Vault("proj", backends=[older, held])
    ref = _plant(v, older, "k", _value())   # the held copy may be the newer one
    for call in (lambda: v.header_for(ref), lambda: v.describe(ref), lambda: v.put("k", _value())):
        with pytest.raises(kv.VaultError) as err:
            call()
        assert "could not be read right now" in str(err.value) and "try again" in str(err.value)
    assert len(older.store) == 1 and held.store == {}   # the refused put wrote nothing
    assert kv.Vault("proj", backends=[older]).header_for(ref)   # neighbour: nothing held, it is used


# ---------------------------------------------- the fold (G1-G7) ----
# Plan revision 2026-11-22 13:22: the two reviews' nits on fix round 1.

def test_vault_sources_are_ascii():
    for path in VAULT_FILES + (Path(__file__),):
        odd = [n for n, line in enumerate(path.read_text("utf-8").splitlines(), 1) if not line.isascii()]
        assert odd == [], "%s: non-ASCII on lines %s; write it as an escape" % (path.name, odd)


@needs_dpapi
def test_put_after_set_aside_starts_new_list(folder, fake):
    v = kv.Vault("proj", backends=[fake], folder=folder)
    a = v.put("a", _value())["ref"]
    _names(folder).write_bytes(b"not a vault file at all\n")
    with pytest.raises(kv.VaultError) as err:
        v.put("c", _value())
    assert "try again to start a new list" in str(err.value)
    info = v.put("c", _value())   # the try the words promise
    assert info["listed"] is True
    assert [i["ref"] for i in v.list_keys()] == [info["ref"]]
    assert len(list(Path(folder).glob("names.damaged-*.enc"))) == 1   # the old list is still kept
    assert v.header_for(a)   # a key from the old list still works by its ref


def test_remove_listed_but_gone_clears(vault, fake):
    ref = vault.put("k", _value())["ref"]
    other = vault.put("other", _value())["ref"]
    del fake.store[vault._target(ref)]   # deleted in Windows' own Credential Manager screen
    dead = [i for i in vault.list_keys() if i["ref"] == ref]
    assert len(dead) == 1 and dead[0]["problem"].startswith("No key")   # listed, in no store
    assert vault.remove(ref) is True   # the listed entry is cleared
    assert [i["ref"] for i in vault.list_keys()] == [other]
    with pytest.raises(kv.VaultError) as err:
        vault.header_for(ref)
    assert kv.REMOVED_WORDS in str(err.value)
    assert vault.remove(vault.ref_for("never-listed")) is False   # neighbour: no key and no listing


class DamagedBackend(FakeBackend):
    """A store whose copy will not open as a vault entry."""

    def read(self, target):
        return b"\x00 not an envelope"


def test_damaged_newer_copy_refuses():
    older, damaged = FakeBackend(), DamagedBackend(where=kv.FILE_WORDS)
    v = kv.Vault("proj", backends=[older, damaged])
    val = _value()
    ref = _plant(v, older, "k", val)   # the older whole copy; the damaged one may be the rotated key
    words = ("The stored copy of %s is damaged and cannot be opened (%s); add the key again."
             % (ref, kv.FILE_WORDS))
    for call in (lambda: v.header_for(ref), lambda: v.child_env({"K": ref}, base={}), lambda: v.describe(ref)):
        with pytest.raises(kv.VaultError) as err:
            call()
        assert str(err.value) == words and val not in str(err.value)
    assert kv.Vault("proj", backends=[older]).header_for(ref)["Authorization"] == "Bearer " + val   # neighbour


@needs_dpapi
def test_dpapi_other_error_is_busy(folder, fake, monkeypatch):
    v = kv.Vault("proj", backends=[fake], folder=folder)
    a = v.put("a", _value())["ref"]
    real_list = _names(folder).read_bytes()
    armoured_junk = (kv.MAGIC + "\nAAAAbm90IGEgcmVhbCBibG9i\n").encode("ascii")   # reaches CryptUnprotectData
    _names(folder).write_bytes(armoured_junk)
    nte_bad_key_state = 0x8009000B   # the profile's master key out of reach: passing, not damage
    monkeypatch.setattr(kv._backends.ctypes, "get_last_error", lambda: nte_bad_key_state)
    with pytest.raises(kv.VaultError) as err:
        v.put("b", _value())
    assert str(err.value) == "%s %s" % (kv.INDEX_WORDS, kv.BUSY_WORDS)
    with pytest.raises(kv.VaultError) as err:
        v.list_keys()
    assert kv.BUSY_WORDS in str(err.value)
    assert _names(folder).read_bytes() == armoured_junk and not list(Path(folder).glob("names.damaged-*"))
    for code in (13, 87):   # neighbours: ERROR_INVALID_DATA, ERROR_INVALID_PARAMETER -- the bytes are bad
        monkeypatch.setattr(kv._backends.ctypes, "get_last_error", lambda code=code: code)
        with pytest.raises(kv.VaultError) as err:
            v.put("b", _value())
        assert "kept aside" in str(err.value)
        for p in Path(folder).glob("names.damaged-*.enc"):
            p.unlink()
        _names(folder).write_bytes(armoured_junk)
    monkeypatch.undo()
    _names(folder).write_bytes(real_list)
    assert [i["ref"] for i in v.list_keys()] == [a]


@needs_dpapi
def test_put_list_write_fails_says_unlisted(folder, fake, monkeypatch):
    v = kv.Vault("proj", backends=[fake], folder=folder)
    assert v.put("a", _value())["listed"] is True

    def held(path, data):
        raise PermissionError("held open past the retry")
    monkeypatch.setattr(kv, "_write_sealed", held)
    val = _value()
    info = v.put("b", val)
    assert info["listed"] is False and v.header_for(info["ref"])["Authorization"] == "Bearer " + val
    monkeypatch.undo()
    assert [i["key_id"] for i in v.list_keys()] == ["a"]   # what "listed": False told the caller
    assert kv.Vault("proj", backends=[FakeBackend()]).put("m", _value())["listed"] is True   # memory list


def test_configure_default_refuses_inside_project(monkeypatch, tmp_path):
    inside = ROOT / "relay" / ("vault-" + secrets.token_hex(6))
    monkeypatch.setenv("HYPERRELAY_VAULT_DIR", str(inside))
    with pytest.raises(kv.VaultError) as err:
        kv.configure("proj")
    assert "project folder" in str(err.value) and kv._DEFAULT is None
    assert not inside.exists()   # nothing is created by the refusal
    with pytest.raises(kv.VaultError):   # the module-level calls take the same default path
        kv.header_for("vault:proj/k")
    monkeypatch.setenv("HYPERRELAY_VAULT_DIR", str(tmp_path / "vault"))
    assert kv.configure("proj").folder == os.path.realpath(str(tmp_path / "vault"))   # neighbour: outside
    assert not (tmp_path / "vault").exists()   # configuring touches no disk
