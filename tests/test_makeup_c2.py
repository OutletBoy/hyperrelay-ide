"""aimakeup part c2 -- the AI's diary (C7).

Plan: docs/PLANS/ide-chat-experience/2026-11-27-aimakeup-build-your-ai-from-five-layers.md
("Part c2 (the diary), re-read against the code at 63f98c27c"; C7's two Inputs rows and
part c2's own Inputs table name every test here). Every test works in pytest's tmp_path:
a temp relay folder, a temp diary folder; no network call, no model call.
"""
from __future__ import annotations

import ast
import asyncio
import io
import json
import os
import socket
import sys
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import pytest

from server.engine_rebuild import mode_state
from server.engine_rebuild.makeup import MakeupRefused, store as store_mod
from server.engine_rebuild.mode_policy import CANONICAL_MODES, Tier, is_tool_available, tool_tier
from server.engine_rebuild.permission_engine import (
    PermissionEngine, PermissionTier, SessionPermConfig,
)
from server.engine_rebuild.tool_base import ToolContext, ToolResult
from server.engine_rebuild.tool_registry import build_session_registry
from server.routes import shared_state as _shared_state

REPO_ROOT = Path(__file__).resolve().parents[1]
OWNER = "mk-owner"
_WINDOWS = sys.platform.startswith("win")


def _d():
    from server.engine_rebuild.makeup import diary
    return diary


# ---------------------------------------------------------------------------
# Isolation: a temp relay folder and a temp diary folder
# ---------------------------------------------------------------------------

@pytest.fixture(autouse=True)
def relay(tmp_path: Path, monkeypatch) -> Path:
    relay_dir = tmp_path / "relay"
    relay_dir.mkdir()
    monkeypatch.setattr(_shared_state.state, "relay_dir", str(relay_dir), raising=False)
    monkeypatch.setattr(_shared_state.state, "active_project_root", str(tmp_path), raising=False)
    return relay_dir


@pytest.fixture
def folder(tmp_path: Path) -> Path:
    path = tmp_path / "diary"
    path.mkdir()
    return path


@pytest.fixture
def sid():
    import uuid
    session = f"mc2-{uuid.uuid4().hex[:12]}"
    yield session
    mode_state.clear(session)


def _tool():
    from server.engine_rebuild.tools.diary_write import DiaryWriteTool
    return DiaryWriteTool()


def _ctx(tmp_path: Path, record_id: str = OWNER) -> ToolContext:
    return ToolContext(session_id="mc2-s", agent_id="req-agent", working_dir=str(tmp_path),
                       makeup_agent_id=record_id)


def _run(params: dict, tmp_path: Path, tool=None, **kw) -> ToolResult:
    """validate, then execute -- the dispatcher's order after the permission stage."""
    tool, ctx = tool or _tool(), _ctx(tmp_path, **kw)
    vr = tool.validate(params, ctx)
    if not vr.result:
        return ToolResult(content=vr.message, is_error=True)
    return tool.execute(params, ctx)


def _registry(tmp_path: Path, mode: str = "code") -> dict:
    return build_session_registry(SessionPermConfig(working_dir=str(tmp_path)), mode=mode)


def _pages(folder: Path) -> list[Path]:
    return sorted(folder.rglob("*.md"))


def _one_sentence(text: str) -> None:
    assert isinstance(text, str) and text.endswith("."), text
    assert ". " not in text.rstrip("."), text
    assert "Traceback" not in text and "Errno" not in text and "Invalid JSON" not in text, text


def _link_dir(target: Path, link: Path) -> None:
    """A junction on Windows (no admin right needed), a symlink elsewhere."""
    try:
        if _WINDOWS:
            import _winapi
            _winapi.CreateJunction(str(target), str(link))
        else:
            os.symlink(str(target), str(link), target_is_directory=True)
    except (OSError, AttributeError) as exc:
        pytest.skip(f"cannot make a directory link here: {exc}")


# ---------------------------------------------------------------------------
# diary settings
# ---------------------------------------------------------------------------

def _settings_file(relay: Path) -> Path:
    return relay / "makeup" / "diary.json"


@pytest.mark.parametrize("content", [
    None,                                            # missing
    "DIR",                                           # unreadable: a folder where the file goes
    "{broken",                                       # torn
    "[1, 2]",                                        # not a dict
    '"on"',                                          # not a dict
    '{"on": "yes", "folder": "FOLDER"}',             # on not a bool
    '{"on": 1, "folder": "FOLDER"}',                 # on not a bool (1 is not True here)
    '{"on": true, "folder": 5}',                     # folder not text
    '{"on": true}',                                  # no folder
    '{"on": true, "folder": ""}',                    # empty folder
])
def test_mc_diary_off(tmp_path, relay, folder, content):
    target = _settings_file(relay)
    target.parent.mkdir(parents=True, exist_ok=True)
    if content == "DIR":
        target.mkdir()
    elif content is not None:
        target.write_text(content.replace("FOLDER", json.dumps(str(folder))[1:-1]),
                          encoding="utf-8")
    state = _d().read_diary(str(relay))
    assert state["on"] is False
    assert isinstance(state["folder"], str)
    assert _d().diary_ready(str(relay)) is None
    assert _tool().is_enabled() is False
    assert "diary_write" not in _registry(tmp_path)
    # the neighbour: the same folder, saved on, offers the tool
    if target.is_dir():
        target.rmdir()
    _d().set_diary(str(relay), True, str(folder))
    assert _d().read_diary(str(relay)) == {"on": True, "folder": str(folder)}
    assert _tool().is_enabled() is True
    assert "diary_write" in _registry(tmp_path)


def test_mc_diary_off_with_no_relay(tmp_path, monkeypatch):
    monkeypatch.setattr(_shared_state.state, "relay_dir", "", raising=False)
    assert _d().read_diary("") == {"on": False, "folder": ""}
    assert _d().read_diary(None) == {"on": False, "folder": ""}
    assert _tool().is_enabled() is False
    with pytest.raises(MakeupRefused) as refused:
        _d().set_diary("", True, str(tmp_path))
    _one_sentence(str(refused.value))


def _refusal_cases(tmp_path: Path, relay: Path, folder: Path):
    a_file = tmp_path / "a-file.txt"
    a_file.write_text("x", encoding="utf-8")
    inside_relay = relay / "sub"
    inside_relay.mkdir()
    d = _d()
    cases = {
        "empty": ("", d.FOLDER_EMPTY),
        "blank": ("   ", d.FOLDER_EMPTY),
        "relative": ("diary-here", d.FOLDER_RELATIVE),
        "dot-relative": (os.path.join(".", "diary"), d.FOLDER_RELATIVE),
        "missing": (str(tmp_path / "no-such-folder"), d.FOLDER_MISSING),
        "a file": (str(a_file), d.FOLDER_NOT_DIR),
        "install root": (str(REPO_ROOT), d.FOLDER_IN_INSTALL),
        "inside install": (str(REPO_ROOT / "tests"), d.FOLDER_IN_INSTALL),
        "relay itself": (str(relay), d.FOLDER_IN_RELAY),
        "inside relay": (str(inside_relay), d.FOLDER_IN_RELAY),
        "dot-dot into relay": (str(folder / ".." / "relay" / "sub"), d.FOLDER_IN_RELAY),
        "300 characters": (str(tmp_path / ("n" * 120) / ("m" * 120) / ("o" * 60)),
                           d.FOLDER_MISSING),
        "nul": (str(tmp_path) + "\x00x", None),          # any one plain sentence
        "too long": ("C:/" + "x" * 5_000, d.FOLDER_TOO_LONG),
    }
    if _WINDOWS:
        cases["drive-relative"] = ("C:diary", d.FOLDER_RELATIVE)
        cases["case change into relay"] = (str(inside_relay).swapcase(), d.FOLDER_IN_RELAY)
        cases["case change into install"] = (str(REPO_ROOT / "tests").upper(), d.FOLDER_IN_INSTALL)
        # Other spellings of the same folder (the spec review, finding 1): each wall both ways.
        for wall, inside, words in (("relay", inside_relay, d.FOLDER_IN_RELAY),
                                    ("install", REPO_ROOT / "tests", d.FOLDER_IN_INSTALL)):
            for name, spelled in _spellings(inside).items():
                cases[f"{name} into {wall}"] = (spelled, words)
    return cases


def _loopback_drive(path: Path, host: str = "localhost") -> str | None:
    """``\\\\<host>\\C$\\...`` for a local drive path, or None when that share is absent."""
    drive, rest = os.path.splitdrive(str(path))
    if len(drive) != 2:
        return None
    unc = "\\\\" + host + "\\" + drive[0] + "$" + rest
    return unc if os.path.exists(unc) else None


def _spellings(path: Path) -> dict:
    """Every other way this machine can spell *path* (Windows): the long-path and device
    prefixes, the loopback admin shares (only where the share answers), a trailing dot or
    space, and the 8.3 short name (only where the volume makes one)."""
    plain = str(path)
    out = {
        "long-path prefix": "\\\\?\\" + plain,
        "device prefix": "\\\\.\\" + plain,
        "trailing dot": plain + ".",
        "trailing space": plain + " ",
    }
    for name, host in (("loopback share", "localhost"), ("loopback address share", "127.0.0.1")):
        unc = _loopback_drive(path, host)
        if unc:
            out[name] = unc
            out[f"long-path {name}"] = "\\\\?\\UNC\\" + unc[2:]
    try:
        import ctypes
        buf = ctypes.create_unicode_buffer(32_768)
        size = ctypes.windll.kernel32.GetShortPathNameW(plain, buf, len(buf))
        if size and buf.value.lower() != plain.lower():
            out["8.3 short name"] = buf.value
    except (AttributeError, OSError):
        pass
    return out


def test_mc_diary_folder_checks(tmp_path, relay, folder, monkeypatch):
    probes: list[str] = []
    real_mkstemp = _d().tempfile.mkstemp

    def watching_mkstemp(*a, **k):
        probes.append(str(k.get("dir")))
        return real_mkstemp(*a, **k)

    monkeypatch.setattr(_d().tempfile, "mkstemp", watching_mkstemp)
    assert len(str(tmp_path / ("n" * 120) / ("m" * 120) / ("o" * 60))) >= 300
    for label, (value, want) in _refusal_cases(tmp_path, relay, folder).items():
        sentence = _d().check_folder(value, str(relay))
        assert sentence is not None, label
        assert want is None or sentence == want, (label, sentence)
        _one_sentence(sentence)
        with pytest.raises(MakeupRefused) as refused:
            _d().set_diary(str(relay), True, value)
        assert str(refused.value) == sentence, label
        assert not _settings_file(relay).exists(), label       # nothing saved
    # no probe file was ever written inside the install or the relay folder
    for where in probes:
        real = os.path.normcase(os.path.realpath(where))
        for wall in (REPO_ROOT, relay):
            wall_real = os.path.normcase(os.path.realpath(wall))
            assert os.path.commonpath([real, wall_real]) != wall_real, where
    # the neighbour: a good folder passes, and leaves no probe file behind
    assert _d().check_folder(str(folder), str(relay)) is None
    assert list(folder.iterdir()) == []
    assert _d().set_diary(str(relay), True, str(folder)) == {"on": True, "folder": str(folder)}
    # a folder whose name only starts like the relay's is outside it
    sibling = tmp_path / "relay-diary"
    sibling.mkdir()
    assert _d().check_folder(str(sibling), str(relay)) is None


def test_mc_diary_folder_checks_relative_that_exists(tmp_path, relay, monkeypatch):
    """A relative path that does name a real folder from here is still refused."""
    (tmp_path / "rel-diary").mkdir()
    monkeypatch.chdir(tmp_path)
    assert os.path.isdir("rel-diary")
    assert _d().check_folder("rel-diary", str(relay)) == _d().FOLDER_RELATIVE
    assert _d().check_folder(str(tmp_path / "rel-diary"), str(relay)) is None


@pytest.mark.skipif(not _WINDOWS, reason="case folds only on a case-blind file system")
def test_mc_diary_folder_checks_case_without_realpath_help(tmp_path, relay, monkeypatch):
    """A case change is caught even where realpath hands the case back as given."""
    inside = relay / "sub"
    inside.mkdir()
    absolute = os.path.abspath
    monkeypatch.setattr(_d().os.path, "realpath", lambda p, strict=False: absolute(p))
    assert _d().check_folder(str(inside).swapcase(), str(relay)) == _d().FOLDER_IN_RELAY


def test_mc_diary_folder_checks_reads_the_live_relay(tmp_path, relay):
    inside = relay / "sub"
    inside.mkdir()
    assert _d().check_folder(str(inside)) is not None          # relay from the server state
    assert _d().check_folder(str(inside), str(relay)) is not None


def test_mc_diary_folder_checks_wrong_types(relay):
    for value in (None, 5, ["C:/x"], {"p": 1}, b"C:/x"):
        sentence = _d().check_folder(value, str(relay))
        assert sentence is not None
        _one_sentence(sentence)
    with pytest.raises(MakeupRefused):
        _d().set_diary(str(relay), "yes", "C:/x")
    with pytest.raises(MakeupRefused):
        _d().set_diary(str(relay), True, 5)
    assert not _settings_file(relay).exists()


def test_mc_diary_folder_checks_link_into_relay(tmp_path, relay):
    """A junction (or symlink) outside the relay folder that leads into it is inside it."""
    inside = relay / "sub"
    inside.mkdir()
    link = tmp_path / "looks-outside"
    _link_dir(inside, link)
    sentence = _d().check_folder(str(link), str(relay))
    assert sentence is not None and "relay" in sentence
    with pytest.raises(MakeupRefused):
        _d().set_diary(str(relay), True, str(link))
    # the neighbour: a link to a folder outside both walls is fine
    outside = tmp_path / "real-diary"
    outside.mkdir()
    link2 = tmp_path / "link-to-real"
    _link_dir(outside, link2)
    assert _d().check_folder(str(link2), str(relay)) is None


def test_mc_diary_folder_checks_link_into_install(tmp_path, relay):
    link = tmp_path / "looks-outside-install"
    _link_dir(REPO_ROOT / "tests", link)
    sentence = _d().check_folder(str(link), str(relay))
    assert sentence is not None and "install" in sentence


@pytest.mark.skipif(not _WINDOWS, reason="these spellings exist only on Windows")
def test_mc_diary_folder_checks_spellings_of_a_good_folder(tmp_path, relay, folder):
    """The neighbour of the spelling cases: a folder outside both walls passes in every
    spelling, and a diary saved under the long-path prefix writes its page inside it."""
    for name, spelled in _spellings(folder).items():
        assert _d().check_folder(spelled, str(relay)) is None, (name, spelled)
    assert [p.name for p in folder.iterdir()] == []            # every probe file removed
    spelled = "\\\\?\\" + str(folder)
    _d().set_diary(str(relay), True, spelled)
    assert _d().diary_ready(str(relay)) == spelled
    _d().append_entry(spelled, OWNER, "Long-path spelling.", now=datetime(2026, 11, 27, 9, 0))
    assert [p.name for p in _pages(folder)] == ["2026-11-27.md"]


@pytest.mark.skipif(not _WINDOWS, reason="admin shares are a Windows spelling")
def test_mc_diary_folder_checks_loopback_share(tmp_path, relay, folder):
    """Named on its own so a machine without the share shows the skip, not a silent pass."""
    inside = relay / "sub"
    inside.mkdir()
    unc = _loopback_drive(inside)
    if unc is None:
        pytest.skip("the loopback admin share (\\\\localhost\\C$) is absent on this machine")
    assert _d().check_folder(unc, str(relay)) == _d().FOLDER_IN_RELAY
    assert _d().check_folder(_loopback_drive(REPO_ROOT / "tests"), str(relay)) == _d().FOLDER_IN_INSTALL
    assert _d().check_folder(_loopback_drive(folder), str(relay)) is None


def _subst(target: Path):
    """Alias *target* as a spare drive letter with ``subst``; returns the letter or None."""
    import subprocess
    for letter in "ZYXWVUTSRQPONMLKJ":
        if os.path.exists(f"{letter}:\\"):
            continue
        done = subprocess.run(["subst", f"{letter}:", str(target)], capture_output=True, text=True)
        if done.returncode == 0 and os.path.isdir(f"{letter}:\\"):
            return letter
    return None


def _unsubst(letter: str) -> None:
    import subprocess
    subprocess.run(["subst", f"{letter}:", "/D"], capture_output=True, text=True)


@pytest.mark.skipif(not _WINDOWS, reason="subst drives are a Windows alias")
def test_mc_diary_folder_checks_subst_alias(tmp_path, relay, folder):
    """A drive letter aliased onto a folder holding a wall: the wall still holds."""
    (relay / "sub").mkdir()
    letter = _subst(tmp_path)
    if letter is None:
        pytest.skip("subst could not alias a spare drive letter here")
    try:
        assert _d().check_folder(f"{letter}:\\relay\\sub", str(relay)) == _d().FOLDER_IN_RELAY
        assert _d().check_folder(f"{letter}:\\relay", str(relay)) == _d().FOLDER_IN_RELAY
        assert _d().check_folder(f"{letter}:\\diary", str(relay)) is None     # the neighbour
    finally:
        _unsubst(letter)
    letter = _subst(REPO_ROOT)
    if letter is None:
        pytest.skip("subst could not alias the install folder here")
    try:
        assert _d().check_folder(f"{letter}:\\tests", str(relay)) == _d().FOLDER_IN_INSTALL
    finally:
        _unsubst(letter)


def test_mc_diary_folder_checks_when_a_stat_fails(tmp_path, relay, folder, monkeypatch):
    """A wall or a folder whose details cannot be read is refused, never judged outside."""
    assert _d().check_folder(str(folder), str(relay)) is None              # the neighbour
    real_stat = os.stat

    def refusing(target):
        def stat(p, *a, **k):
            if os.path.normcase(os.path.abspath(str(p))) == os.path.normcase(str(target)):
                raise PermissionError(13, "denied")
            return real_stat(p, *a, **k)
        return stat

    for target in (relay, folder):
        monkeypatch.setattr(os, "stat", refusing(target))
        sentence = _d().check_folder(str(folder), str(relay))
        assert sentence is not None, target
        _one_sentence(sentence)
        if _WINDOWS or target == relay:   # POSIX's exists() reads a failed stat as missing
            assert sentence == _d().FOLDER_UNCHECKABLE, (target, sentence)
        with pytest.raises(MakeupRefused):
            _d().set_diary(str(relay), True, str(folder))
        monkeypatch.setattr(os, "stat", real_stat)
    assert not _settings_file(relay).exists()


def test_mc_diary_folder_checks_wall_not_made(tmp_path, folder):
    """A relay folder that does not exist holds nothing, so a good folder still passes,
    and a folder spelled to sit under where it would be is refused only if it exists."""
    missing = tmp_path / "relay-not-made"
    assert _d().check_folder(str(folder), str(missing)) is None
    assert _d().check_folder(str(missing / "sub"), str(missing)) == _d().FOLDER_MISSING


def test_mc_diary_install_root_is_the_server_packages_folder():
    import server
    want = os.path.normcase(os.path.realpath(Path(server.__file__).resolve().parent.parent))
    assert os.path.normcase(os.path.realpath(_d().install_root())) == want


def test_mc_diary_folder_checks_unwritable(tmp_path, relay, folder, monkeypatch):
    def refuse(*_a, **_k):
        raise PermissionError("no write here")

    monkeypatch.setattr(_d().tempfile, "mkstemp", refuse)
    sentence = _d().check_folder(str(folder), str(relay))
    assert sentence is not None and "write" in sentence
    _one_sentence(sentence)
    with pytest.raises(MakeupRefused):
        _d().set_diary(str(relay), True, str(folder))
    assert not _settings_file(relay).exists()


def test_mc_diary_folder_gone(tmp_path, relay, folder):
    _d().set_diary(str(relay), True, str(folder))
    tool = _tool()
    assert tool.is_enabled() and "diary_write" in _registry(tmp_path)
    folder.rmdir()
    # next turn: not offered
    assert _d().diary_ready(str(relay)) is None
    assert tool.is_enabled() is False
    assert "diary_write" not in _registry(tmp_path)
    # this turn: execute refuses in plain words and writes nothing
    res = tool.execute({"text": "Today went well."}, _ctx(tmp_path))
    assert res.is_error is True and "Traceback" not in res.content
    assert "folder" in res.content
    assert not folder.exists()
    # the setting itself is kept, so the person sees which folder went away
    assert _d().read_diary(str(relay)) == {"on": True, "folder": str(folder)}


def test_mc_diary_switch_off_mid_chat(tmp_path, relay, folder):
    _d().set_diary(str(relay), True, str(folder))
    tool = _tool()
    assert tool.validate({"text": "One."}, _ctx(tmp_path)).result
    _d().set_diary(str(relay), False, str(folder))
    res = tool.execute({"text": "Two."}, _ctx(tmp_path))
    assert res.is_error is True and "switched off" in res.content
    assert _pages(folder) == []
    assert "diary_write" not in _registry(tmp_path)


def test_mc_diary_settings_atomic(tmp_path, relay, folder, monkeypatch):
    other = tmp_path / "diary-two"
    other.mkdir()
    writes: list[Path] = []
    real_atomic = store_mod.atomic_write_text

    def watching(path, text):
        writes.append(Path(path))
        return real_atomic(path, text)

    monkeypatch.setattr(store_mod, "atomic_write_text", watching)
    _d().set_diary(str(relay), True, str(folder))
    _d().set_diary(str(relay), True, str(other))
    assert writes == [_settings_file(relay)] * 2               # through the one atomic writer
    assert _d().read_diary(str(relay)) == {"on": True, "folder": str(other)}   # last wins
    # many saves at once: the file is always whole, and one of them won
    errors: list[BaseException] = []

    def save(n):
        try:
            _d().set_diary(str(relay), n % 2 == 0, str(folder if n % 3 else other))
        except BaseException as exc:   # pragma: no cover - reported below
            errors.append(exc)

    threads = [threading.Thread(target=save, args=(n,)) for n in range(12)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    final = json.loads(_settings_file(relay).read_text(encoding="utf-8"))
    assert set(final) == {"on", "folder"} and final["folder"] in (str(folder), str(other))
    assert [p.name for p in _settings_file(relay).parent.iterdir()] == ["diary.json"]
    # a failed save: refused in plain words, the earlier setting stands
    before = _settings_file(relay).read_bytes()

    def broken(path, text):
        raise OSError("disk full")

    monkeypatch.setattr(store_mod, "atomic_write_text", broken)
    with pytest.raises(MakeupRefused) as refused:
        _d().set_diary(str(relay), True, str(folder))
    _one_sentence(str(refused.value))
    assert _settings_file(relay).read_bytes() == before


def test_mc_diary_off_keeps_the_folder(tmp_path, relay, folder):
    _d().set_diary(str(relay), True, str(folder))
    # off with no folder given: the saved one stays
    assert _d().set_diary(str(relay), False) == {"on": False, "folder": str(folder)}
    # off with any folder: saved as given, unchecked (the person's pick is remembered)
    gone = str(tmp_path / "not-made-yet")
    assert _d().set_diary(str(relay), False, gone) == {"on": False, "folder": gone}
    # on again with no folder given: the saved one is checked
    with pytest.raises(MakeupRefused):
        _d().set_diary(str(relay), True)
    Path(gone).mkdir()
    assert _d().set_diary(str(relay), True) == {"on": True, "folder": gone}
    # off with a folder that is not text: refused
    with pytest.raises(MakeupRefused):
        _d().set_diary(str(relay), False, 7)


def test_mc_lock_for_is_public_and_the_old_name_stays():
    assert store_mod._lock_for is store_mod.lock_for
    a = store_mod.lock_for(Path("x") / "page.md")
    assert store_mod.lock_for(Path("x") / "page.md") is a


# ---------------------------------------------------------------------------
# diary entries
# ---------------------------------------------------------------------------

def _on(relay: Path, folder: Path) -> None:
    _d().set_diary(str(relay), True, str(folder))


def test_mc_diary_entry_limits(tmp_path, relay, folder, monkeypatch):
    _on(relay, folder)
    limit = _d().MAX_ENTRY_CHARS
    assert limit == 20_000
    for params in ({}, {"text": ""}, {"text": "   \n"}, {"text": 5}, {"text": ["a"]}):
        res = _run(params, tmp_path)
        assert res.is_error is True, params
        _one_sentence(res.content)
    res = _run({"text": "d" * 20_001}, tmp_path)
    assert res.is_error is True and "20,000" in res.content and "20,001" in res.content
    # refused at validate, so no card is ever shown for it (checks_before_card)
    vr = _tool().validate({"text": "d" * 20_001}, _ctx(tmp_path))
    assert vr.result is False and "20,000" in vr.message
    assert _tool().validate({"text": "d" * 20_000}, _ctx(tmp_path)).result is True
    assert _pages(folder) == []
    res = _run({"text": "d" * 20_000}, tmp_path)
    assert res.is_error is False, res.content
    assert ("d" * 20_000) in _pages(folder)[0].read_text(encoding="utf-8")
    # append_entry guards itself too
    with pytest.raises(MakeupRefused):
        _d().append_entry(str(folder), OWNER, "")
    with pytest.raises(MakeupRefused):
        _d().append_entry(str(folder), OWNER, "x" * 20_001)
    # the description is built from the one constant, never restated
    desc = _tool().description()
    assert "20,000 characters" in desc
    for words in ("your own", "never read back", "folder"):
        assert words in desc, words
    monkeypatch.setattr(_d(), "MAX_ENTRY_CHARS", 12_345)
    assert "12,345 characters" in _tool().description() and "20,000" not in _tool().description()
    assert _run({"text": "e" * 12_346}, tmp_path).is_error is True


def test_mc_diary_page_by_date(tmp_path, relay, folder):
    before_midnight = datetime(2026, 11, 30, 23, 59, 30)
    after_midnight = before_midnight + timedelta(seconds=40)
    p1 = Path(_d().append_entry(str(folder), OWNER, "Late night.", now=before_midnight))
    p2 = Path(_d().append_entry(str(folder), OWNER, "Early morning.", now=after_midnight))
    assert p1.relative_to(folder.resolve()).as_posix() == "2026/11/2026-11-30.md"
    assert p2.relative_to(folder.resolve()).as_posix() == "2026/12/2026-12-01.md"
    assert p1.read_text(encoding="utf-8") == f"## 23:59 -- {OWNER}\n\nLate night.\n\n"
    assert p2.read_text(encoding="utf-8") == f"## 00:00 -- {OWNER}\n\nEarly morning.\n\n"
    # a time with a zone is read in local time
    aware = datetime(2026, 6, 1, 12, 0, tzinfo=timezone.utc)
    local = aware.astimezone()
    p3 = Path(_d().append_entry(str(folder), OWNER, "Zoned.", now=aware))
    assert p3.name == f"{local:%Y-%m-%d}.md"
    assert p3.read_text(encoding="utf-8").startswith(f"## {local:%H:%M} -- ")
    # the profile: newlines and # removed; empty is "no profile"
    p4 = Path(_d().append_entry(str(folder), "a#b\nc\r", "One.", now=before_midnight))
    p5 = Path(_d().append_entry(str(folder), "", "Two.", now=before_midnight))
    p6 = Path(_d().append_entry(str(folder), "#\n", "Three.", now=before_midnight))
    assert p4 == p5 == p6 == p1
    text = p1.read_text(encoding="utf-8")
    assert "## 23:59 -- abc\n\nOne.\n\n" in text
    assert text.count("## 23:59 -- no profile\n\n") == 2
    # no date given: today's local date, and the tool writes under makeup_agent_id
    _on(relay, folder)
    stamp = datetime.now()
    res = _run({"text": "Now."}, tmp_path, record_id="p#1\nq")
    assert res.is_error is False, res.content
    page = folder / f"{stamp:%Y}" / f"{stamp:%m}" / f"{stamp:%Y-%m-%d}.md"
    if not page.exists():          # the clock crossed midnight between the two reads
        stamp = datetime.now()
        page = folder / f"{stamp:%Y}" / f"{stamp:%m}" / f"{stamp:%Y-%m-%d}.md"
    assert "-- p1q\n\nNow.\n\n" in page.read_text(encoding="utf-8")
    assert f"{stamp:%Y-%m-%d}" in res.content


def test_mc_diary_entry_keeps_a_hand_edited_page_apart(folder):
    when = datetime(2026, 11, 27, 9, 5)
    page = Path(_d().append_entry(str(folder), OWNER, "First.", now=when))
    with open(page, "a", encoding="utf-8", newline="\n") as handle:
        handle.write("The person's own line, no newline")
    _d().append_entry(str(folder), OWNER, "Second.\r\nLine two.\n\n", now=when)
    text = page.read_text(encoding="utf-8")
    assert text.endswith("no newline\n\n## 09:05 -- mk-owner\n\nSecond.\nLine two.\n\n")
    assert "\r" not in text


def test_mc_diary_two_writers(tmp_path, folder, monkeypatch):
    when = datetime(2026, 11, 27, 10, 0)
    bodies = [chr(ord("a") + n) * 5_000 for n in range(8)]
    errors: list[BaseException] = []

    def write(body):
        try:
            _d().append_entry(str(folder), f"chat-{body[0]}", body, now=when)
        except BaseException as exc:   # pragma: no cover - reported below
            errors.append(exc)

    threads = [threading.Thread(target=write, args=(b,)) for b in bodies]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    page = _pages(folder)[0]
    text = page.read_text(encoding="utf-8")
    for body in bodies:
        assert f"## 10:00 -- chat-{body[0]}\n\n{body}\n\n" in text      # whole, not interleaved
    assert text.count("## 10:00 -- ") == 8
    # a failed append leaves the page exactly as it was
    before = page.read_bytes()
    real_write = os.write

    def half_then_fail(fd, data):
        real_write(fd, bytes(data[: len(data) // 2]))
        raise OSError("disk full")

    monkeypatch.setattr(_d(), "_os_write", half_then_fail)
    with pytest.raises(MakeupRefused) as refused:
        _d().append_entry(str(folder), OWNER, "Will not land.", now=when)
    _one_sentence(str(refused.value))
    assert page.read_bytes() == before
    # a failed first entry of a new day leaves no page at all
    with pytest.raises(MakeupRefused):
        _d().append_entry(str(folder), OWNER, "Nor this.", now=when + timedelta(days=1))
    assert _pages(folder) == [page]


def test_mc_diary_failed_append_through_the_tool(tmp_path, relay, folder, monkeypatch):
    _on(relay, folder)

    def fail(fd, data):
        raise OSError("disk full")

    monkeypatch.setattr(_d(), "_os_write", fail)
    res = _run({"text": "Will not land."}, tmp_path)
    assert res.is_error is True and "Traceback" not in res.content and "disk" in res.content
    assert _pages(folder) == []


def test_mc_diary_page_cannot_leave_the_folder(tmp_path, relay, folder):
    """A year folder inside the diary that is really a link into the relay folder: refused."""
    when = datetime(2026, 11, 27, 9, 0)
    _link_dir(relay, folder / "2026")
    with pytest.raises(MakeupRefused) as refused:
        _d().append_entry(str(folder), OWNER, "Escape?", now=when)
    _one_sentence(str(refused.value))
    assert list(relay.iterdir()) == []          # not even a month folder made at the far end


def test_mc_diary_page_hardlink_refused(tmp_path, relay, folder):
    """A page name that is a hard link to a file outside the diary: nothing is written to
    either name. The neighbour: a page the diary makes itself (one link) is written."""
    when = datetime(2026, 11, 27, 9, 0)
    victim = tmp_path / "outside.md"
    victim.write_bytes(b"VICTIM\n")
    month = folder / "2026" / "11"
    month.mkdir(parents=True)
    page = month / "2026-11-27.md"
    try:
        os.link(victim, page)
    except (OSError, NotImplementedError, AttributeError) as exc:
        pytest.skip(f"hard links cannot be made here: {exc}")
    with pytest.raises(MakeupRefused) as refused:
        _d().append_entry(str(folder), OWNER, "Through the link?", now=when)
    assert str(refused.value) == _d().ENTRY_LEFT_FOLDER
    assert victim.read_bytes() == b"VICTIM\n"
    assert page.read_bytes() == b"VICTIM\n"
    assert os.stat(page).st_nlink == 2                          # the link was left as found
    fresh = Path(_d().append_entry(str(folder), OWNER, "A fresh page.", now=when + timedelta(days=1)))
    assert os.stat(fresh).st_nlink == 1
    assert "A fresh page." in fresh.read_text(encoding="utf-8")


# ---------------------------------------------------------------------------
# the tool: tier by mode, words, census
# ---------------------------------------------------------------------------

_EXPECT = {
    "code": PermissionTier.ASK_USER,
    "semi_auto": PermissionTier.SAFE_AUTO,
    "auto": PermissionTier.SAFE_AUTO,
    "bypass": PermissionTier.SAFE_AUTO,
    "no-such-mode": PermissionTier.ASK_USER,     # an unknown mode reads as code and asks
}
_NOT_OFFERED = ("strict_chat", "web_chat", "chat", "heartbeat")


def test_mc2_diary_tier_by_mode(tmp_path, relay, folder, sid):
    _on(relay, folder)
    assert set(_EXPECT) | set(_NOT_OFFERED) | {"plan"} >= set(CANONICAL_MODES)
    assert tool_tier("diary_write") is Tier.EDIT
    tool = _tool()
    params = {"text": "A good day."}
    engine = PermissionEngine(SessionPermConfig(working_dir=str(tmp_path), yolo_mode=False))

    def decide():
        pre = engine.check_permission("diary_write", params, session_id=sid, tool=tool)
        return engine.apply_yolo(pre, tool=tool, session_id=sid, params=params).tier

    for mode, want in _EXPECT.items():
        mode_state.set_mode(sid, mode)
        assert is_tool_available("diary_write", mode)
        assert "diary_write" in _registry(tmp_path, mode)
        assert decide() is want, mode
    for mode in _NOT_OFFERED:
        assert not is_tool_available("diary_write", mode), mode
        assert "diary_write" not in _registry(tmp_path, mode), mode
    # plan mode offers the EDIT tier only for plan files: a diary entry is refused there
    mode_state.set_mode(sid, "plan")
    assert decide() is PermissionTier.BLOCK
    # a mode changed mid-turn: the live mode decides the next call
    mode_state.set_mode(sid, "auto")
    first = decide()
    mode_state.set_mode(sid, "code")
    assert (first, decide()) == (PermissionTier.SAFE_AUTO, PermissionTier.ASK_USER)


def test_mc2_diary_tool_shape(tmp_path):
    tool = _tool()
    assert tool.name == "diary_write"
    schema = tool.input_schema()
    # persona c1b: add (the default) needs only text; edit and delete name an entry
    assert list(schema["properties"]) == ["action", "text", "date", "heading", "occurrence"]
    assert schema["required"] == []
    assert tool.path_params() == () and tool.non_path_class()
    assert tool.is_destructive({"text": "x"}) is False
    assert tool.is_read_only({"text": "x"}) is False
    assert tool.checks_before_card is True
    desc = tool.description().lower()
    assert "instructions" in desc and "person" in desc
    from server.engine_rebuild import tools as tools_pkg
    import server.engine_rebuild as er
    assert "DiaryWriteTool" in tools_pkg.__all__ and "DiaryWriteTool" in er.__all__
    assert er.DiaryWriteTool is tools_pkg.DiaryWriteTool


def test_mc2_diary_tool_refuses_when_off(tmp_path, relay):
    res = _run({"text": "Hello."}, tmp_path)
    assert res.is_error is True and "switched off" in res.content
    _one_sentence(res.content)


# ---------------------------------------------------------------------------
# the route
# ---------------------------------------------------------------------------

class _Handler:
    def __init__(self, path, body=None, raw=None):
        data = raw if raw is not None else (json.dumps(body).encode("utf-8") if body is not None else b"")
        self.path = path
        self.headers = {"Content-Length": str(len(data))}
        self.rfile = io.BytesIO(data)
        self.wfile = io.BytesIO()
        self.status = None
        self.close_connection = False

    def send_response(self, code):
        self.status = code

    def send_header(self, *_a):
        pass

    def end_headers(self):
        pass

    def reply(self):
        return json.loads(self.wfile.getvalue().decode("utf-8"))


def _call(verb, path, body=None, raw=None):
    from server import routes
    h = _Handler(path, body, raw)
    handled = {"GET": routes.dispatch_get, "POST": routes.dispatch_post}[verb](h)
    return handled, h


def test_mc2_route_get(relay, folder):
    handled, h = _call("GET", "/api/makeup/diary")
    assert handled and h.status == 200
    reply = h.reply()
    assert reply["ok"] is True and reply["on"] is False and reply["folder"] == ""
    assert reply["limit"] == 20_000 and reply["problem"] == ""
    _d().set_diary(str(relay), True, str(folder))
    handled, h = _call("GET", "/api/makeup/diary")
    assert h.reply()["on"] is True and h.reply()["folder"] == str(folder)
    assert h.reply()["problem"] == ""
    folder.rmdir()
    handled, h = _call("GET", "/api/makeup/diary")
    assert h.status == 200 and h.reply()["on"] is True
    _one_sentence(h.reply()["problem"])
    # a profile's documents are still routed as before
    handled, h = _call("GET", "/api/makeup/mk-01/doc/soul")
    assert handled and h.status == 200 and h.reply()["text"] == ""


def test_mc2_route_post_round_trip(relay, folder):
    handled, h = _call("POST", "/api/makeup/diary", {"on": True, "folder": str(folder)})
    assert handled and h.status == 200, h.reply()
    assert h.reply() == {"ok": True, "on": True, "folder": str(folder)}
    assert _d().read_diary(str(relay)) == {"on": True, "folder": str(folder)}


def test_mc2_route_off_keeps_folder(tmp_path, relay, folder):
    _call("POST", "/api/makeup/diary", {"on": True, "folder": str(folder)})
    handled, h = _call("POST", "/api/makeup/diary", {"on": False})
    assert h.status == 200 and h.reply()["folder"] == str(folder) and h.reply()["on"] is False
    anywhere = str(tmp_path / "not-made")
    handled, h = _call("POST", "/api/makeup/diary", {"on": False, "folder": anywhere})
    assert h.status == 200 and h.reply() == {"ok": True, "on": False, "folder": anywhere}
    handled, h = _call("POST", "/api/makeup/diary", {"on": True, "folder": ""})
    assert h.status == 400
    _one_sentence(h.reply()["error"])
    assert _d().read_diary(str(relay)) == {"on": False, "folder": anywhere}


@pytest.mark.parametrize("path,body,raw,status", [
    ("/api/makeup/diary", None, b"", 400),                                  # no body
    ("/api/makeup/diary", None, b"{broken", 400),                           # torn
    ("/api/makeup/diary", None, b"[1]", 400),                               # not an object
    ("/api/makeup/diary", None, b"\xff\xfe", 400),                          # not text
    ("/api/makeup/diary", {"folder": "C:/x"}, None, 400),                   # no on
    ("/api/makeup/diary", {"on": "yes", "folder": "C:/x"}, None, 400),      # on not a bool
    ("/api/makeup/diary", {"on": 1, "folder": "C:/x"}, None, 400),          # on not a bool
    ("/api/makeup/diary", {"on": True, "folder": 5}, None, 400),            # folder not text
    ("/api/makeup/diary", {"on": True, "folder": "relative"}, None, 400),   # a bad folder
    ("/api/makeup/diary?actor=ai", {"on": False}, None, 403),               # the AI, in the query
    ("/api/makeup/diary", {"on": False, "actor": "ai"}, None, 403),         # the AI, in the body
])
def test_mc2_route_refusals(relay, path, body, raw, status):
    handled, h = _call("POST", path, body, raw)
    assert handled and h.status == status, (h.status, h.reply())
    reply = h.reply()
    assert reply["ok"] is False
    _one_sentence(reply["error"])
    assert not _settings_file(relay).exists()


def test_mc2_route_refusals_no_relay(monkeypatch, folder):
    monkeypatch.setattr(_shared_state.state, "relay_dir", "", raising=False)
    for verb, body in (("GET", None), ("POST", {"on": True, "folder": str(folder)})):
        handled, h = _call(verb, "/api/makeup/diary", body)
        assert handled and h.status == 503, verb
        _one_sentence(h.reply()["error"])


def test_mc2_route_ai_refusal_names_the_diary(relay):
    handled, h = _call("POST", "/api/makeup/diary", {"on": True, "actor": "ai"})
    assert "diary" in h.reply()["error"]


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_mc2_diary_route_person_only(tmp_path, relay, monkeypatch):
    """The AI's terminal cannot reach the diary's switch in auto or bypass: the fifth wall
    refuses the call with its own words, before any command runs."""
    from server.engine_rebuild.confinement import a3_overseer, bypass_walls
    from server.engine_rebuild.confinement.person_only_routes import (
        PERSON_ONLY_ROUTES, match_person_only_text,
    )
    from server.engine_rebuild.stream_events import ToolUseBlock
    from server.engine_rebuild.tool_dispatcher import dispatch_tool_use
    from server.engine_rebuild.tools.bash_tool import BashTool

    for sub in ("confinement", "egress", "audit", "snapshots"):
        (relay / sub).mkdir(parents=True, exist_ok=True)
    (relay / "a3_overseer.json").write_text(
        json.dumps({"enabled": True, "source": "user", "sensitivity": "standard"}) + "\n",
        encoding="utf-8")
    (relay / "config.json").write_text("{}\n", encoding="utf-8")
    (relay / "security_settings.json").write_text("{}\n", encoding="utf-8")

    async def _reviewer_allows(effect_set, pre, final, **kw):
        from server.engine_rebuild.confinement.a3_verdict_application import A3ReviewResult
        return A3ReviewResult(final, None, None, consulted=False)

    monkeypatch.setattr(a3_overseer, "review", _reviewer_allows)
    port = _free_port()
    monkeypatch.setattr(_shared_state.state, "port", port, raising=False)
    url = f"http://127.0.0.1:{port}/api/makeup/diary"
    assert match_person_only_text(f"curl -X POST {url}") == "/api/makeup"
    assert PERSON_ONLY_ROUTES["/api/makeup/"] == PERSON_ONLY_ROUTES["/api/soul"]
    words = next(w["label"] for w in bypass_walls.BYPASS_WALLS
                 if w["id"] == bypass_walls.WALL_PERSON_ONLY)
    assert words == "This IDE's own buttons, reached from the AI's terminal or web tools"
    ws = tmp_path / "ws"
    ws.mkdir()
    cmd = (f"curl -s -X POST -H 'Content-Type: application/json' -d "
           f"'{{\"on\":true,\"folder\":\"{tmp_path.as_posix()}/x\"}}' {url}")
    for mode in ("bypass", "auto"):
        session = f"mc2-wall-{mode}"
        mode_state.set_mode(session, mode)
        try:
            eng = PermissionEngine(SessionPermConfig(working_dir=str(ws)))
            ctx = ToolContext(session_id=session, agent_id="agent-1", working_dir=str(ws))
            block, _ = asyncio.run(dispatch_tool_use(
                ToolUseBlock(tool_use_id=f"tu-{mode}", name="bash", input={"command": cmd}),
                ctx, {"bash": BashTool()}, eng))
            assert block.is_error is True and words in block.content, (mode, block.content)
        finally:
            mode_state.clear(session)
    assert not _settings_file(relay).exists()


# ---------------------------------------------------------------------------
# prompt reach: the diary never enters a prompt
# ---------------------------------------------------------------------------

_DIARY_NAMES = {"read_diary", "check_folder", "set_diary", "diary_ready", "append_entry",
                "MAX_ENTRY_CHARS", "diary"}
_MAY_IMPORT = {
    "server/engine_rebuild/makeup/__init__.py",
    "server/engine_rebuild/tools/diary_write.py",
    "server/routes/makeup.py",
    # persona b1: places.py takes install_root (the IDE's folder, the home's wall) and
    # parts.py the one appender (for Dreams); neither reads a diary page.
    "server/engine_rebuild/persona/places.py",
    "server/engine_rebuild/persona/parts.py",
}


def _imports_diary(tree: ast.AST, rel: str) -> bool:
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            if any(a.name.endswith("makeup.diary") for a in node.names):
                return True
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            if module.endswith("makeup.diary") or (node.level and module == "diary"):
                return True
            in_makeup = module.endswith("engine_rebuild.makeup") or (
                node.level and rel.startswith("server/engine_rebuild/makeup/") and module == "")
            if in_makeup and any(a.name in _DIARY_NAMES for a in node.names):
                return True
    return False


def test_mc2_diary_never_in_prompt(tmp_path, relay, folder):
    # 1. no module but the tool, the route and the package surface imports the diary
    readers = []
    for path in (REPO_ROOT / "server").rglob("*.py"):
        rel = path.relative_to(REPO_ROOT).as_posix()
        if rel.startswith("server/engine/") or rel == "server/engine_rebuild/makeup/diary.py":
            continue
        source = path.read_text(encoding="utf-8", errors="replace")
        if "diary" not in source:
            continue
        if _imports_diary(ast.parse(source), rel):
            readers.append(rel)
    assert sorted(readers) == sorted(_MAY_IMPORT)
    # the scanner sees an import (its negative): a builder that imported it would be named
    assert _imports_diary(ast.parse("from server.engine_rebuild.makeup.diary import read_diary"),
                          "server/engine_rebuild/section_builders.py")
    assert _imports_diary(ast.parse("from server.engine_rebuild.makeup import append_entry"),
                          "server/engine_rebuild/section_builders.py")
    # 2. a whole 20,000-character entry never appears in an assembled prompt
    from server.engine_rebuild.assembler import PromptCompilationConfig, assemble
    from server.engine_rebuild.makeup import parse_makeup
    _on(relay, folder)
    marker = "DIARYMARK"
    entry = (marker + "-") * (20_000 // (len(marker) + 1))
    entry = entry + "z" * (20_000 - len(entry))
    res = _run({"text": entry}, tmp_path)
    assert res.is_error is False, res.content
    (relay / "roles.json").write_text(json.dumps({"coder": {
        "name": "Coder", "description": "writes code",
        "system_instruction": "You write careful, tested code."}}), encoding="utf-8")
    cfg = PromptCompilationConfig(
        agent_name="mk", agent_id=OWNER, provider="anthropic", model="claude-opus-5-5",
        project_root=str(folder), relay_dir=str(relay),
        enabled_tools=("file_read", "diary_write"),
        session_context={"is_interactive": True, "skills_available": False,
                         "user_home_override": str(folder), "managed_etc_override": str(folder)},
        role_id="coder", agent_display_name="Mk", interaction_mode="code",
        makeup=parse_makeup({"soul": {"on": True}, "dreams": {"on": True}}),
        makeup_agent_id=OWNER)
    with patch("server.engine_rebuild.assembler.gather_environment", return_value=None):
        payload = assemble(cfg)
    whole = "\n".join(str(s) for s in payload.segments)
    assert whole and marker not in whole
