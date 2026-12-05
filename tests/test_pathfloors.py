"""pathfloors (permsafe-B part 2, items 9-14): the secret and protected path
floors hold however a path is spelled.

Plan: docs/PLANS/rebuild-engine/2026-09-26-pathfloors-secret-and-protected-paths-hold-every-spelling.md
(Astra findings 10, 2, 11, 8, 14, 12). Every row calls the classifier, the
effect resolver or the gate -- nothing here runs a command.

  9  the key folder itself (`~/.ssh`, not a file in it) is secret;
  10 `\\\\?\\`, `\\\\.\\` and `\\\\?\\UNC\\` spellings are read as the plain path
     before any containment check, and a device path with no plain spelling
     is unresolved;
  11 anything after a folder change (cd, pushd, Set-Location ...) is unresolved;
  12 an always-ask card still goes through the gate's floors (only BLOCK skips);
  13 a trusted writer's change during a long run is not restored away;
  14 a PowerShell `$variable` path is unresolved.
"""
from __future__ import annotations

import json
import os
import re
import sys
import threading
from pathlib import Path

import pytest

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from server.engine_rebuild import mode_state  # noqa: E402
from server.engine_rebuild.confinement import grant_singleton  # noqa: E402
from server.engine_rebuild.confinement import protected_integrity as pi  # noqa: E402
from server.engine_rebuild.confinement.effects import (  # noqa: E402
    Effect,
    EffectSet,
    _canon,
    resolve_effects,
)
from server.engine_rebuild.confinement.gate import enforce  # noqa: E402
from server.engine_rebuild.confinement.path_spelling import plain_spelling  # noqa: E402
from server.engine_rebuild.confinement.protected_paths import is_protected_path  # noqa: E402
from server.engine_rebuild.confinement.reach import is_under  # noqa: E402
from server.engine_rebuild.confinement.secret_paths import is_secret_path  # noqa: E402
from server.engine_rebuild.mode_policy import _AVAILABILITY  # noqa: E402
from server.engine_rebuild.permission_engine import (  # noqa: E402
    PermissionDecision,
    PermissionEngine,
    PermissionTier,
    SessionPermConfig,
)
from server.engine_rebuild.tools.bash_tool import BashTool  # noqa: E402
from server.engine_rebuild.tools.file_delete import FileDeleteTool  # noqa: E402
from server.engine_rebuild.tools.file_edit import FileEditTool  # noqa: E402
from server.engine_rebuild.tools.file_read import FileReadTool  # noqa: E402
from server.engine_rebuild.tools.file_write import FileWriteTool  # noqa: E402
from server.engine_rebuild.tools.powershell_tool import PowerShellTool  # noqa: E402
from server.routes.shared_state import state  # noqa: E402

MODES = tuple(_AVAILABILITY)
WIN = sys.platform == "win32"
win_only = pytest.mark.skipif(not WIN, reason="Windows path spellings")

#: Every tool name a row uses -> its REAL tool class, so the bypass promotion
#: really runs (spec F5 / CQ G: a None tool made apply_yolo a no-op).
TOOLS = {"bash": BashTool, "powershell": PowerShellTool, "file_read": FileReadTool,
         "file_write": FileWriteTool, "file_edit": FileEditTool,
         "file_delete": FileDeleteTool}


@pytest.fixture(autouse=True)
def _fresh():
    mode_state._reset_for_tests()
    grant_singleton._reset_for_tests()
    yield
    grant_singleton._reset_for_tests()
    mode_state._reset_for_tests()


@pytest.fixture
def ws(tmp_path):
    root = tmp_path / "ws"
    root.mkdir()
    (root / "notes.txt").write_text("n\n", encoding="utf-8")
    (root / "sub").mkdir()
    return root


@pytest.fixture
def relay(tmp_path, monkeypatch):
    rd = tmp_path / "relay"
    for d in ("confinement", "egress", "audit", "snapshots"):
        (rd / d).mkdir(parents=True)
    (rd / "a3_overseer.json").write_text('{"enabled": true}\n', encoding="utf-8")
    (rd / "config.json").write_text('{"a": 1}\n', encoding="utf-8")
    (rd / "confinement" / "path-grants.json").write_text('{"grants": []}\n', encoding="utf-8")
    (rd / "egress" / "host-grants.json").write_text('{"hosts": []}\n', encoding="utf-8")
    (rd / "audit" / "s1.jsonl").write_text('{"ts": "t0"}\n', encoding="utf-8")
    monkeypatch.setattr(state, "relay_dir", str(rd), raising=False)
    pi.reset_state()
    import server.engine_rebuild.tool_dispatcher as td
    monkeypatch.setattr(td, "_audit_log", None, raising=False)
    yield rd
    pi.reset_state()


def _eng(ws):
    return PermissionEngine(SessionPermConfig(working_dir=str(ws)))


def _final(ws, tool, params, mode):
    """The production chain, as tool_dispatcher composes it."""
    sid = f"pathfloors-{mode}"
    mode_state.set_mode(sid, mode)
    t = TOOLS[tool]()
    eng = _eng(ws)
    pre = eng.check_permission(tool, params, session_id=sid, tool=t)
    eset = resolve_effects(tool, params, eng.root)
    gated = enforce(pre, eset, session_id=sid, workspace_root=eng.root, pointed=eng.pointed)
    return eng.apply_yolo(gated, tool=t, session_id=sid)


def _block_everywhere(ws, tool, params):
    for mode in MODES:
        out = _final(ws, tool, params, mode)
        assert out.tier is PermissionTier.BLOCK, (mode, params, out.tier, out.reason)


def _never_auto_everywhere(ws, tool, params):
    for mode in MODES:
        out = _final(ws, tool, params, mode)
        assert out.tier is not PermissionTier.SAFE_AUTO, (mode, params, out.reason)


def _es(tool, *effects, incomplete=False):
    return EffectSet(tool, tuple(effects), (), (), incomplete, ())


def _gate(ws, pre, eset):
    return enforce(pre, eset, session_id="s", workspace_root=str(Path(ws).resolve()),
                   pointed=frozenset())


def _q(p) -> str:
    """Single-quote *p* for a bash command line."""
    return "'" + str(p) + "'"


# ---------------------------------------------------------------------------
# Item 9 -- the key folder itself is secret.
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("name", [".ssh", ".aws", ".gnupg", ".azure", ".gcloud", ".vault",
                                  ".SSH", ".Aws"])
def test_item9_the_key_folder_itself_is_secret(tmp_path, name):
    assert is_secret_path(tmp_path / name)
    assert is_secret_path(Path(str(tmp_path / name) + os.sep))          # trailing separator
    assert is_secret_path(tmp_path / name / "id_rsa")                   # a file inside, as before


@pytest.mark.parametrize("name", ["ssh", ".sshx", "x.ssh", "aws", ".awsconfig", "docs"])
def test_item9_a_folder_that_only_looks_alike_is_not_secret(tmp_path, name):
    assert not is_secret_path(tmp_path / name)


@pytest.mark.parametrize("command", [
    "grep -r key ~/.ssh", "cat ~/.aws/", "grep -rl BEGIN ~/.gnupg", "cp -r ~/.ssh ./stolen",
    "tar -czf k.tgz ~/.ssh", "grep -ri secret {home}/.aws",
])
def test_item9_a_command_aimed_at_the_key_folder_blocks_everywhere(ws, command):
    _block_everywhere(ws, "bash", {"command": command.format(home=Path.home().as_posix())})


def test_item9_the_file_tools_block_the_key_folder_itself(ws):
    for tool, params in [("file_read", {"path": str(Path.home() / ".ssh")}),
                         ("list_dir", {"path": str(Path.home() / ".aws")})]:
        d = _eng(ws).check_permission(tool, params, session_id="s")
        assert d.tier is PermissionTier.BLOCK, (tool, d.reason)


# ---------------------------------------------------------------------------
# Item 10 -- Windows prefixes are read as the plain path.
# ---------------------------------------------------------------------------

@win_only
@pytest.mark.parametrize("raw, plain", [
    ("\\\\?\\C:\\a\\b", "C:\\a\\b"),
    ("\\\\.\\C:\\a\\b", "C:\\a\\b"),
    ("//?/C:/a/b", "C:/a/b"),
    ("//./c:/a/b", "c:/a/b"),
    ("\\\\?\\c:\\", "c:\\"),
    ("\\\\?\\UNC\\srv\\share\\x", "\\\\srv\\share\\x"),
    ("//?/unc/srv/share/x", "\\\\srv\\share/x"),
    ("\\\\srv\\share\\x", "\\\\srv\\share\\x"),
    ("C:\\a", "C:\\a"),
    ("rel\\a", "rel\\a"),
    ("", ""),
])
def test_item10_plain_spelling(raw, plain):
    assert plain_spelling(raw) == plain


@win_only
@pytest.mark.parametrize("raw", [
    "\\\\?\\GLOBALROOT\\Device\\HarddiskVolume3\\x",
    "\\\\.\\PhysicalDrive0",
    "\\\\?\\Volume{01234567-0000-0000-0000-000000000000}\\x",
    "\\\\.\\pipe\\x",
    "\\\\?\\",
    "\\\\.\\",
    "\\\\?\\UNC\\",
    "\\\\?\\UNC\\srv",
])
def test_item10_a_device_path_has_no_plain_spelling_so_it_is_unresolved(ws, raw):
    assert plain_spelling(raw) is None
    canon, note = _canon(raw, str(ws))
    assert canon is None and note


@win_only
@pytest.mark.parametrize("prefix", ["\\\\?\\", "\\\\.\\", "//?/"])
def test_item10_a_prefixed_path_canonicalises_to_the_plain_path(ws, prefix):
    target = ws / "sub" / "x.txt"
    canon, _note = _canon(prefix + str(target), str(ws))
    assert canon == str(target.resolve())


@win_only
@pytest.mark.parametrize("prefix", ["\\\\?\\", "\\\\.\\", "//?/"])
@pytest.mark.parametrize("rel", ["config.json", "a3_overseer.json", "confinement/path-grants.json",
                                 "audit/s1.jsonl", "confinement/new/never-existed.json"])
def test_item10_a_prefixed_protected_path_is_protected(relay, prefix, rel):
    target = str(relay / rel)
    if prefix == "//?/":
        target = target.replace("\\", "/")
    assert is_protected_path(prefix + target)
    assert is_protected_path(prefix + target.upper())                    # case difference


@win_only
def test_item10_a_prefixed_unrelated_path_is_not_protected(relay, tmp_path):
    assert not is_protected_path("\\\\?\\" + str(tmp_path / "other" / "config.json"))


@win_only
@pytest.mark.parametrize("prefix", ["\\\\?\\", "\\\\.\\"])
@pytest.mark.parametrize("tool", ["file_write", "file_edit", "file_delete"])
def test_item10_the_file_tools_block_a_prefixed_protected_path(ws, relay, prefix, tool):
    params = {"path": prefix + str(relay / "config.json"), "content": "{}",
              "old_string": "a", "new_string": "b"}
    _block_everywhere(ws, tool, params)


@win_only
@pytest.mark.parametrize("prefix", ["\\\\?\\", "\\\\.\\"])
def test_item10_the_file_tools_block_a_prefixed_system_folder(ws, prefix):
    windir = os.environ.get("WINDIR", "C:\\Windows")
    params = {"path": prefix + windir + "\\System32\\hr-pathfloors-x.dll", "content": "x"}
    _block_everywhere(ws, "file_write", params)


@win_only
@pytest.mark.parametrize("prefix", ["\\\\?\\", "\\\\.\\"])
def test_item10_powershell_blocks_a_prefixed_protected_path(ws, relay, prefix):
    for cmd in [f"Set-Content -Path '{prefix}{relay / 'config.json'}' -Value x",
                f"Remove-Item '{prefix}{relay / 'a3_overseer.json'}'",
                f"'x' > '{prefix}{relay / 'config.json'}'"]:
        _block_everywhere(ws, "powershell", {"command": cmd})


@win_only
def test_item10_a_device_path_write_never_runs_on_its_own(ws):
    for cmd in ["Set-Content -Path '\\\\?\\GLOBALROOT\\Device\\HarddiskVolume3\\x' -Value y",
                "Remove-Item '\\\\?\\Volume{01234567-0000-0000-0000-000000000000}\\x'"]:
        _never_auto_everywhere(ws, "powershell", {"command": cmd})
    _never_auto_everywhere(ws, "file_write", {"path": "\\\\.\\PhysicalDrive0", "content": "x"})


@win_only
def test_item10_containment_reads_the_plain_spelling(ws):
    root = str(ws.resolve())
    assert is_under("\\\\?\\" + root + "\\a", root)
    assert is_under(root + "\\a", "\\\\?\\" + root)
    assert not is_under("\\\\?\\GLOBALROOT\\x", root)
    assert not is_under("\\\\?\\" + root + "x\\a", root)                   # sibling, not child


@win_only
def test_item10_a_network_path_is_outside_the_workspace_in_either_spelling(ws):
    for raw in ["\\\\srv\\share\\x.txt", "\\\\?\\UNC\\srv\\share\\x.txt"]:
        d = _eng(ws).check_permission("file_write", {"path": raw, "content": "x"}, session_id="s")
        assert d.tier is not PermissionTier.SAFE_AUTO, (raw, d.reason)
        assert d.resolved_path is None or d.resolved_path.startswith("\\\\srv"), d.resolved_path


@win_only
def test_item10_dotdot_into_the_relay_is_protected(ws, relay):
    raw = "\\\\?\\" + str(ws) + "\\..\\relay\\config.json"
    _block_everywhere(ws, "file_write", {"path": raw, "content": "x"})
    _block_everywhere(ws, "file_write", {"path": str(ws / ".." / "relay" / "config.json"),
                                         "content": "x"})


def _short_name(p: Path):
    if not WIN:
        return None
    import ctypes
    buf = ctypes.create_unicode_buffer(1024)
    n = ctypes.windll.kernel32.GetShortPathNameW(str(p), buf, 1024)
    return buf.value if n and buf.value.lower() != str(p).lower() else None


@win_only
def test_item10_an_8dot3_short_name_of_the_relay_is_protected(tmp_path, monkeypatch):
    long_dir = tmp_path / "relay-with-a-long-name"
    (long_dir / "confinement").mkdir(parents=True)
    (long_dir / "config.json").write_text("{}", encoding="utf-8")
    monkeypatch.setattr(state, "relay_dir", str(long_dir), raising=False)
    short = _short_name(long_dir)
    if short is None:
        pytest.skip("8.3 short names are switched off on this volume")
    assert is_protected_path(short + "\\config.json")
    assert is_protected_path("\\\\?\\" + short + "\\config.json")


@win_only
def test_item10_a_junction_into_the_relay_is_protected(ws, relay):
    import _winapi
    link = ws / "j"
    _winapi.CreateJunction(str(relay), str(link))
    try:
        assert is_protected_path(link / "config.json")
        assert is_protected_path("\\\\?\\" + str(link / "config.json"))
        _block_everywhere(ws, "file_write", {"path": str(link / "config.json"), "content": "x"})
    finally:
        os.rmdir(link)


def test_item10_a_symlink_into_the_relay_is_protected(ws, relay):
    link = ws / "s"
    try:
        os.symlink(str(relay), str(link), target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("this account may not create symlinks")
    try:
        assert is_protected_path(link / "config.json")
        _block_everywhere(ws, "file_write", {"path": str(link / "config.json"), "content": "x"})
    finally:
        os.unlink(link) if os.path.islink(link) else os.rmdir(link)


# ---------------------------------------------------------------------------
# Item 11 -- a folder change makes the paths after it unresolved.
# ---------------------------------------------------------------------------

CD_BASH = [
    "cd sub && echo x > f.txt", "cd .. ; cat notes.txt", "cd ~/.aws && cat credentials",
    "pushd sub; touch y; popd", "cd sub; rm -f notes.txt", "(cd sub && cp a b)",
    "cd /tmp && tee out.txt < notes.txt", "builtin cd sub && touch y", "cd sub\ntouch y",
    "chdir sub && touch y", "cd - && touch y",
]
CD_PS = [
    "Set-Location sub; Set-Content f.txt x", "sl ..; Remove-Item notes.txt",
    "Push-Location sub; New-Item y; Pop-Location", "cd ~/.aws; Get-Content credentials",
    "chdir sub; Copy-Item a b", "set-location C:\\; 'x' > f.txt",
]


@pytest.mark.parametrize("command", CD_BASH)
def test_item11_bash_paths_after_a_folder_change_are_unresolved(ws, command):
    es = resolve_effects("bash", {"command": command}, str(ws))
    assert es.resolution_incomplete, (command, es.notes)
    _never_auto_everywhere(ws, "bash", {"command": command})


@pytest.mark.parametrize("command", CD_PS)
def test_item11_powershell_paths_after_a_folder_change_are_unresolved(ws, command):
    es = resolve_effects("powershell", {"command": command}, str(ws))
    assert es.resolution_incomplete, (command, es.notes)
    _never_auto_everywhere(ws, "powershell", {"command": command})


@pytest.mark.parametrize("tool, command", [
    ("bash", "cd sub"), ("bash", "cd sub && pytest -q"), ("bash", "cat notes.txt"),
    ("bash", "ls sub"), ("bash", "echo cd > words.txt"), ("bash", "grep -r cd ."),
    ("powershell", "Set-Location sub"), ("powershell", "Get-Content notes.txt"),
])
def test_item11_no_folder_change_or_no_path_after_it_resolves_as_before(ws, tool, command):
    es = resolve_effects(tool, {"command": command}, str(ws))
    assert not es.resolution_incomplete, (command, es.notes)


def test_item11_the_note_says_why(ws):
    es = resolve_effects("bash", {"command": "cd sub && touch y"}, str(ws))
    assert any("folder" in n for n in es.notes), es.notes


# ---------------------------------------------------------------------------
# Item 12 -- an always-ask card still meets the floors.
# ---------------------------------------------------------------------------

_ALWAYS = PermissionDecision(tier=PermissionTier.ASK_USER, reason="floor card", never_auto=True)


def test_item12_an_always_ask_card_on_a_secret_blocks(ws):
    out = _gate(ws, _ALWAYS, _es("bash", Effect(str(ws / ".env"), "READ", "shell_extraction")))
    assert out.tier is PermissionTier.BLOCK, out.reason


def test_item12_an_always_ask_card_on_a_protected_file_blocks(ws, relay):
    out = _gate(ws, _ALWAYS, _es("bash", Effect(str(relay / "config.json"), "WRITE", "redirect")))
    assert out.tier is PermissionTier.BLOCK, out.reason


def test_item12_an_always_ask_card_on_a_system_folder_blocks(ws):
    windir = os.environ.get("WINDIR", "C:\\Windows") if WIN else "/etc"
    target = windir + ("\\System32\\x.dll" if WIN else "/x.conf")
    out = _gate(ws, _ALWAYS, _es("bash", Effect(target, "WRITE", "redirect")))
    assert out.tier is PermissionTier.BLOCK, out.reason


@pytest.mark.parametrize("effect", [
    lambda ws: Effect(str(ws / "notes.txt"), "WRITE", "param"),
    lambda ws: Effect(str(ws.parent / "away" / "x.py"), "WRITE", "param"),
])
def test_item12_an_always_ask_card_with_no_floor_hit_is_returned_unchanged(ws, effect):
    out = _gate(ws, _ALWAYS, _es("bash", effect(ws)))
    assert out is _ALWAYS                              # never softened into a reach card


def test_item12_a_block_still_skips_the_gate(ws):
    pre = PermissionDecision(tier=PermissionTier.BLOCK, reason="danger")
    out = _gate(ws, pre, _es("bash", Effect(str(ws / ".env"), "READ", "shell_extraction")))
    assert out is pre


@pytest.mark.parametrize("command", [
    "source x.sh; cat ~/.aws/credentials", "PATH=. cat .env", "find . -name x -delete; cat .env",
    "eval 'touch y'; cat ~/.ssh/id_rsa",
])
def test_item12_the_chain_blocks_a_secret_behind_an_always_ask_card(ws, command):
    _block_everywhere(ws, "bash", {"command": command})


# ---------------------------------------------------------------------------
# Item 14 -- a PowerShell `$variable` path is unresolved.
# ---------------------------------------------------------------------------

PS_VARS = [
    "Get-Content $HOME\\x.txt", "Set-Content $p hi", "Remove-Item $env:TEMP\\y",
    "Copy-Item notes.txt ${env:APPDATA}\\z", "'x' > $f", "Get-Content -Path $target",
    "New-Item -ItemType File $($base + '\\n.txt')", "Add-Content $PSScriptRoot\\log.txt x",
]


@pytest.mark.parametrize("command", PS_VARS)
def test_item14_a_powershell_variable_path_is_unresolved(ws, command):
    es = resolve_effects("powershell", {"command": command}, str(ws))
    assert es.resolution_incomplete, (command, es.notes)
    _never_auto_everywhere(ws, "powershell", {"command": command})


@pytest.mark.parametrize("command", [
    "Get-Content notes.txt", "Set-Content out.txt hi", "$x = 5", "Get-ChildItem",
    "Write-Output $x",
])
def test_item14_a_literal_path_or_no_path_resolves_as_before(ws, command):
    es = resolve_effects("powershell", {"command": command}, str(ws))
    assert not es.resolution_incomplete, (command, es.notes)


# ---------------------------------------------------------------------------
# Item 13 -- a trusted writer's change during a long run survives.
# ---------------------------------------------------------------------------

def test_item13_a_trusted_save_during_a_long_run_survives(relay):
    window = pi.begin_window()                       # a long shell run starts
    assert window is not None
    with pi.trusted_write(relay / "config.json"):    # the Settings page saves meanwhile
        (relay / "config.json").write_text('{"a": 2}\n', encoding="utf-8")
    assert pi.verify_and_restore(window, "bash", "s") == ""   # the run ends
    assert (relay / "config.json").read_text(encoding="utf-8") == '{"a": 2}\n'


def test_item13_the_one_call_route_writer_is_trusted_too(relay):
    """`write_json_trusted` (the Settings, soft-limit and skills saves) is the
    same trusted write in one call."""
    window = pi.begin_window()
    pi.write_json_trusted(relay / "config.json", {"a": 3}, indent=2)
    assert pi.verify_and_restore(window, "bash", "s") == ""
    assert json.loads((relay / "config.json").read_text(encoding="utf-8")) == {"a": 3}


def test_item13_a_trusted_new_file_in_a_protected_folder_is_guarded_from_then_on(relay):
    """A file a trusted writer creates under `confinement/` joins the baseline:
    a later tamper is put back. A file in a sibling folder whose NAME starts
    with the protected one (`confinement-old/`) is not the relay's business."""
    window = pi.begin_window()
    new = relay / "confinement" / "new.json"
    near = relay / "confinement-old" / "x.json"
    near.parent.mkdir()
    with pi.trusted_write(new, near):
        new.write_text('{"ok": 1}\n', encoding="utf-8")
        near.write_text('{"ok": 1}\n', encoding="utf-8")
    assert str(new) in window.dir_existing
    assert all("confinement-old" not in k for k in window.dir_existing)
    new.write_text('{"ok": 666}\n', encoding="utf-8")                 # tamper
    near.write_text('{"ok": 666}\n', encoding="utf-8")
    assert pi.verify_and_restore(window, "bash", "s") != ""
    assert new.read_text(encoding="utf-8") == '{"ok": 1}\n'
    assert near.read_text(encoding="utf-8") == '{"ok": 666}\n'       # not ours


def test_item13_a_save_that_fails_part_way_raises_and_frees_the_lock(relay):
    """Failure mid-way: the writer's error reaches its caller unchanged, the
    lock is released (another thread can take it), and the net still guards
    the file afterwards."""
    window = pi.begin_window()
    with pytest.raises(OSError):
        with pi.trusted_write(relay / "config.json"):
            raise OSError("disk full")
    took = []

    def take_and_give_back():
        ok = pi._lock.acquire(timeout=2)
        took.append(ok)
        if ok:
            pi._lock.release()

    t = threading.Thread(target=take_and_give_back)
    t.start()
    t.join(5)
    assert took == [True]
    (relay / "config.json").write_text('{"a": 666}\n', encoding="utf-8")  # tamper
    assert pi.verify_and_restore(window, "bash", "s") != ""
    assert (relay / "config.json").read_text(encoding="utf-8") == '{"a": 1}\n'


def test_item13_a_failed_reread_after_a_save_shuts_the_executors(relay, monkeypatch):
    """Guard-the-guard: when the refresh cannot read the saved file back, the
    baseline cannot be trusted, so the opaque executors are refused."""
    window = pi.begin_window()

    def boom(_p):
        raise OSError("locked")

    monkeypatch.setattr(pi, "_read_bytes", boom)
    with pi.trusted_write(relay / "config.json"):
        pass
    assert pi.executor_fail_closed()
    monkeypatch.undo()
    pi.verify_and_restore(window, "bash", "s")


def test_item13_an_untrusted_change_is_still_restored(relay):
    window = pi.begin_window()
    (relay / "config.json").write_text('{"a": 666}\n', encoding="utf-8")
    assert pi.verify_and_restore(window, "bash", "s") != ""
    assert (relay / "config.json").read_text(encoding="utf-8") == '{"a": 1}\n'


def test_item13_a_tamper_after_a_trusted_save_goes_back_to_the_save(relay):
    window = pi.begin_window()
    with pi.trusted_write(relay / "config.json"):
        (relay / "config.json").write_text('{"a": 2}\n', encoding="utf-8")
    (relay / "config.json").write_text('{"a": 666}\n', encoding="utf-8")
    assert pi.verify_and_restore(window, "bash", "s") != ""
    assert (relay / "config.json").read_text(encoding="utf-8") == '{"a": 2}\n'


def test_item13_every_open_window_learns_the_save(relay):
    w1, w2 = pi.begin_window(), pi.begin_window()    # two sessions, two long runs
    with pi.trusted_write(relay / "a3_overseer.json"):
        (relay / "a3_overseer.json").write_text('{"enabled": false}\n', encoding="utf-8")
    assert pi.verify_and_restore(w1, "bash", "s1") == ""
    assert pi.verify_and_restore(w2, "powershell", "s2") == ""
    assert "false" in (relay / "a3_overseer.json").read_text(encoding="utf-8")


def test_item13_a_trusted_grant_file_change_and_delete_survive(relay):
    window = pi.begin_window()
    grants = relay / "confinement" / "path-grants.json"
    with pi.trusted_write(grants):
        grants.write_text('{"grants": ["x"]}\n', encoding="utf-8")
    snap = relay / "audit" / "s1.jsonl"
    with pi.trusted_write(snap):
        snap.write_text('{"ts": "rotated"}\n', encoding="utf-8")
    assert pi.verify_and_restore(window, "bash", "s") == ""
    assert "x" in grants.read_text(encoding="utf-8")
    assert "rotated" in snap.read_text(encoding="utf-8")


def test_item13_a_trusted_save_of_an_absent_file_survives(relay):
    (relay / "a3_overseer.json").unlink()
    window = pi.begin_window()
    with pi.trusted_write(relay / "a3_overseer.json"):
        (relay / "a3_overseer.json").write_text('{"enabled": true}\n', encoding="utf-8")
    assert pi.verify_and_restore(window, "bash", "s") == ""
    assert (relay / "a3_overseer.json").is_file()


def test_item13_a_differently_spelled_trusted_path_still_refreshes(relay):
    window = pi.begin_window()
    spelled = str(relay / "config.json").upper() if WIN else str(relay / "config.json")
    with pi.trusted_write(spelled):
        (relay / "config.json").write_text('{"a": 3}\n', encoding="utf-8")
    assert pi.verify_and_restore(window, "bash", "s") == ""


def test_item13_a_closed_window_is_forgotten(relay):
    window = pi.begin_window()
    pi.verify_and_restore(window, "bash", "s")
    assert window not in pi._open_windows_for_tests()


def test_item13_a_save_cannot_land_between_the_check_and_the_restore(relay, monkeypatch):
    """The restore pass holds the writers' lock: a save that starts while the
    pass runs waits for it, then lands on top -- it is never overwritten."""
    window = pi.begin_window()
    (relay / "config.json").write_text('{"a": 666}\n', encoding="utf-8")    # tamper
    started, saved = threading.Event(), threading.Event()
    real_restore = pi._restore

    def slow_restore(p, base):
        started.set()
        saved.wait(0.3)                    # a save racing in here must be held off
        return real_restore(p, base)

    monkeypatch.setattr(pi, "_restore", slow_restore)

    def save():
        started.wait(5)
        with pi.trusted_write(relay / "config.json"):
            (relay / "config.json").write_text('{"a": 2}\n', encoding="utf-8")
        saved.set()

    t = threading.Thread(target=save)
    t.start()
    pi.verify_and_restore(window, "bash", "s")
    t.join(5)
    assert (relay / "config.json").read_text(encoding="utf-8") == '{"a": 2}\n'


def test_item13_trusted_write_is_harmless_when_nothing_is_open(relay):
    with pi.trusted_write(relay / "config.json"):
        (relay / "config.json").write_text('{"a": 4}\n', encoding="utf-8")
    assert (relay / "config.json").read_text(encoding="utf-8") == '{"a": 4}\n'


def test_item13_trusted_write_is_harmless_when_the_relay_is_unbound(monkeypatch, tmp_path):
    monkeypatch.setattr(state, "relay_dir", "", raising=False)
    f = tmp_path / "config.json"
    with pi.trusted_write(f):
        f.write_text("{}", encoding="utf-8")
    assert f.read_text(encoding="utf-8") == "{}"


def test_item14_a_braced_variable_is_one_word_not_a_block():
    """`${env:APPDATA}` is a variable; reading it as a `{ }` block split the path
    and ran `env:APPDATA` as a command name (found while building item 14)."""
    from server.engine_rebuild.powershell_danger import ps_command_pairs
    assert ps_command_pairs("Copy-Item a ${env:APPDATA}\\z") == [
        ("Copy-Item", ("a", "${env:APPDATA}\\z"))]
    assert ps_command_pairs("Get-Content ${x}") == [("Get-Content", ("${x}",))]


@pytest.mark.parametrize("command", ["Set-Content out.txt $text", "Add-Content log.txt $line"])
def test_item14_known_over_card_a_variable_in_the_text_argument(ws, command):
    """KNOWN OVER-CARD, pinned so a fix flips it on purpose: the resolver
    reads these cmdlets' second positional (the text, `-Value`) as a path too
    (pre-existing: `Set-Content out.txt hi` records a write to `hi`), so a
    variable there reads as a variable PATH and the command always asks. The
    safe side; binding `-Path` / `-Value` by position is the next size up."""
    es = resolve_effects("powershell", {"command": command}, str(ws))
    assert es.resolution_incomplete, es.notes


# The writers that change a protected file during normal use, each wrapped in
# `trusted_write` (measured 2026-09-29 by the census below).
TRUSTED_WRITERS = {
    "server/engine_rebuild/confinement/grant_store.py": "reach grant store",
    "server/engine_rebuild/confinement/egress.py": "egress grant store",
    "server/engine_rebuild/confinement/a3_config.py": "overseer consent",
    "server/engine_rebuild/confinement/security_settings.py": "security settings",
    "server/engine_rebuild/confinement/audit_log.py": "audit trim and retention",
    "server/engine_rebuild/tools/config_tool.py": "the model's gated config tool",
    "server/routes/settings.py": "Settings save and the soft-limit save",
    "server/routes/settings_config_key.py": "the one-key Settings save",
    "server/routes/context.py": "the RAG settings save and key clear",
    "server/routes/skills.py": "skills scan settings",
    "server/routes/engine_rebuild_web_search_delegate.py": "web-search delegate",
    "server/engine_rebuild/web_search_delegate.py": "web-search 'don't ask again' rules (webfinish)",
}
# Files that name a protected file AND write something, but never write a
# protected file while a tool can run. Each carries its reason.
NOT_WRITERS = {
    "server/agent_manager.py": "reads config.json; writes roster/roles files",
    "server/checkpoint_engine.py": "reads config.json only",
    "server/engine_rebuild/customization_migration.py": "refuses to touch config.json",
    "server/engine_rebuild/timeout_config.py": "writes tool_timeouts.json, not protected",
    "server/routes/files.py": "reads config.json only",
    "server/user_data.py": "first-run setup writes a MISSING config.json before any tool runs",
    "server/engine_rebuild/confinement/protected_integrity.py": "the net itself",
    "server/engine_rebuild/skill_catalog.py": "writes .pinpals/skills/<id>/config.json, a per-skill file, never a protected root",
    "server/engine_rebuild/wheel_stats.py": "reads soul.json and chat files to count tokens; the only 'w' is in a comment (engineimports-c)",
}
_PROTECTED_NAMES = re.compile(
    r"config\.json|a3_overseer|path-grants|host-grants|SECURITY_SETTINGS_FILENAME"
    r"|_grant_file|_project_file")
_WRITES = re.compile(
    r"os\.replace\(|\.replace\((self\._|path|tmp)|write_text\(|write_bytes\("
    r"|open\([^)]*['\"]w['\"]|\.unlink\(|write_json_trusted\(")


def test_item13_every_protected_file_writer_is_trusted_or_explained():
    """The named enforcer for TRUSTED_WRITERS (ADR-072): a new file that names a
    protected file and writes must wrap its write in `trusted_write` (and join
    the list) or say here why it is not a writer. A missed writer is a
    legitimate save that a long shell run restores away."""
    found = set()
    for py in (_PROJECT_ROOT / "server").rglob("*.py"):
        rel = py.relative_to(_PROJECT_ROOT).as_posix()
        if rel.startswith("server/engine/"):
            continue                              # frozen Stable engine
        src = py.read_text(encoding="utf-8", errors="replace")
        if _PROTECTED_NAMES.search(src) and _WRITES.search(src):
            found.add(rel)
    audit = "server/engine_rebuild/confinement/audit_log.py"   # names no file; writes audit/
    unexplained = found - set(TRUSTED_WRITERS) - set(NOT_WRITERS)
    assert not unexplained, f"wire trusted_write or explain: {sorted(unexplained)}"
    for rel in TRUSTED_WRITERS:
        src = (_PROJECT_ROOT / rel).read_text(encoding="utf-8")
        assert "with trusted_write(" in src or "write_json_trusted(" in src, rel
        assert rel in found or rel == audit, f"{rel} no longer writes a protected file"


def test_item13_the_real_security_settings_save_survives_a_long_run(relay):
    import dataclasses
    from server.engine_rebuild.confinement import security_settings as ss
    ss.save_security_settings(str(relay), ss.SecuritySettings())   # file exists at start
    window = pi.begin_window()
    changed = dataclasses.replace(ss.SecuritySettings(), reach_cards=False)
    ss.save_security_settings(str(relay), changed)                 # the user saves meanwhile
    assert pi.verify_and_restore(window, "bash", "s") == ""
    assert ss.load_security_settings(str(relay)).reach_cards is False


def test_item13_the_real_settings_config_save_survives_a_long_run(relay):
    from server.routes.settings_config_key import _write_config_atomic
    window = pi.begin_window()
    _write_config_atomic(str(relay / "config.json"), {"a": 9})
    assert pi.verify_and_restore(window, "bash", "s") == ""
    assert '"a": 9' in (relay / "config.json").read_text(encoding="utf-8")


def test_item13_the_real_grant_store_write_survives_a_long_run(relay):
    from server.engine_rebuild.confinement.grant_store import GrantStore
    store = GrantStore(relay / "confinement" / "path-grants.json")
    window = pi.begin_window()
    store._write_project_locked([{"path": "C:/x", "scope": "project"}])
    assert pi.verify_and_restore(window, "bash", "s") == ""
    assert "C:/x" in (relay / "confinement" / "path-grants.json").read_text(encoding="utf-8")


# ===========================================================================
# REVISION ROUND 1 (dispatch 2026-09-29-permsafe-b-fix-implement.md).
# ===========================================================================

def test_fix8_every_harness_tool_name_is_its_real_tool():
    for name, cls in TOOLS.items():
        assert cls().name == name, (name, cls)
    with pytest.raises(KeyError):
        TOOLS["no_such_tool"]


def test_fix8_the_bypass_step_really_runs_for_the_file_tools_and_powershell(ws):
    """With the real tool a plain card IS promoted in bypass, so the
    `_never_auto_everywhere` rows for these tools measure the real chain."""
    assert _final(ws, "powershell", {"command": "Get-ChildItem"}, "bypass").tier \
        is PermissionTier.SAFE_AUTO
    assert _final(ws, "file_write", {"path": str(ws / "new.txt"), "content": "x"},
                  "bypass").tier is PermissionTier.SAFE_AUTO


# -- fix 6: Windows drops trailing dots and spaces, and reads `::$DATA` -----

@win_only
@pytest.mark.parametrize("raw, plain", [
    ("C:\\w\\.env.", "C:\\w\\.env"), ("C:\\w\\.env ", "C:\\w\\.env"),
    ("C:\\w\\.env. .", "C:\\w\\.env"), ("C:\\w\\.env::$DATA", "C:\\w\\.env"),
    ("C:\\w\\.env::$data", "C:\\w\\.env"), ("C:\\w\\sub.\\f", "C:\\w\\sub\\f"),
    ("C:/w/sub. /f.", "C:/w/sub/f"), ("C:\\w\\..\\x", "C:\\w\\..\\x"),
    ("C:\\w\\.\\x", "C:\\w\\.\\x"), ("C:\\w\\...", "C:\\w\\..."),
    ("\\\\?\\C:\\w\\.env.", "C:\\w\\.env."),      # the prefix keeps the name literal
    ("C:\\w\\a.b", "C:\\w\\a.b"), ("C:\\w\\.env:alt", "C:\\w\\.env:alt"),
])
def test_fix6_plain_spelling_drops_what_windows_drops(raw, plain):
    assert plain_spelling(raw) == plain


@win_only
@pytest.mark.parametrize("exists", [True, False])
@pytest.mark.parametrize("tool, params", [
    ("powershell", {"command": "Get-Content .env."}),
    ("powershell", {"command": "Get-Content '.env '"}),
    ("powershell", {"command": "cat .env."}),
    ("powershell", {"command": "Get-Content .env::$DATA"}),
    ("powershell", {"command": "gc '.\\.env. .'"}),
    ("bash", {"command": "cat .env."}),
    ("file_read", {"path": ".env."}),
    ("file_read", {"path": ".env::$DATA"}),
])
def test_fix6_a_windows_spelling_of_a_secret_meets_the_secret_floor(ws, tool, params, exists):
    """Same tier as the plain spelling, in every mode, whether or not the
    file is there yet."""
    if exists:
        (ws / ".env").write_text("K=1\n", encoding="utf-8")
    plain = {k: (v.replace(".env::$DATA", ".env").replace(".env. .", ".env")
                 .replace(".env.", ".env").replace("'.env '", ".env"))
             for k, v in params.items()}
    for mode in MODES:
        got = _final(ws, tool, params, mode)
        want = _final(ws, tool, plain, mode)
        assert got.tier is want.tier, (mode, params, got.reason, want.reason)
        assert got.tier is not PermissionTier.SAFE_AUTO, (mode, params, got.reason)


# -- fix 7: a key folder listed into a program that reads what it is given --

@pytest.mark.parametrize("command", [
    "Get-ChildItem ~\\.ssh | Get-Content", "gci ~/.ssh | gc", "ls ~/.ssh | cat",
    "Get-ChildItem -Path ~/.ssh -File | Get-Content",
    "Get-ChildItem ~/.ssh -Recurse | Where-Object Length | Get-Content",
    "dir -LiteralPath ~/.aws | Copy-Item -Destination x",
    "Get-ChildItem -Path:~/.gnupg | Select-String key",
    "Get-ChildItem ~/.ssh,notes.txt | Get-Content",
])
def test_fix7_a_key_folder_piped_into_a_reader_is_stopped(ws, command):
    _block_everywhere(ws, "powershell", {"command": command})


@pytest.mark.parametrize("command", [
    "Get-Content `.env", "Get-Content .e`nv", "gc ~/.s`sh/id_rsa",
    "Copy-Item `.env x.txt",
])
def test_fix5_a_backtick_spelling_of_a_secret_is_stopped(ws, command):
    """The backtick escapes outside quotes (spec F4): `` `.env `` IS `.env`,
    which the literal reading used to miss."""
    _block_everywhere(ws, "powershell", {"command": command})


@pytest.mark.parametrize("command", [
    "Get-ChildItem ~/.ssh | Select-Object Name", "Get-ChildItem | Get-Content",
    "Get-ChildItem -Filter *.txt | Get-Content", "Get-ChildItem ~/.ssh",
])
def test_fix7_listing_names_or_a_workspace_pipe_is_as_before(ws, command):
    d = _final(ws, "powershell", {"command": command}, "bypass")
    assert d.tier is PermissionTier.SAFE_AUTO, (command, d.reason)


# -- fix 9: a trusted save during a run never adopts the run's own change ----

def _tamper(relay, text='{"a": 666, "ceiling": "never ask"}\n'):
    (relay / "config.json").write_text(text, encoding="utf-8")


def test_fix9_a_save_over_a_running_commands_change_is_refused_and_put_back(relay):
    """CQ I13 (the launder probe): the route reads the file OUTSIDE the lock,
    changes one key and writes it all back. The run's change must not become
    the baseline. The save is refused in plain words, the file is put back,
    and the run's own check reports the change."""
    window = pi.begin_window()
    _tamper(relay)                                            # the running command
    config = json.loads((relay / "config.json").read_text(encoding="utf-8"))
    config["soft"] = 5                                        # the Settings save
    with pytest.raises(pi.TamperedDuringSave) as err:
        pi.write_json_trusted(relay / "config.json", config, indent=2)
    assert "still running" in str(err.value) and "save again" in str(err.value)
    assert (relay / "config.json").read_text(encoding="utf-8") == '{"a": 1}\n'
    assert pi.verify_and_restore(window, "bash", "s") != ""  # reported with the run
    assert (relay / "config.json").read_text(encoding="utf-8") == '{"a": 1}\n'
    pi.write_json_trusted(relay / "config.json", {"a": 1, "soft": 5}, indent=2)
    assert json.loads((relay / "config.json").read_text(encoding="utf-8"))["soft"] == 5


def test_fix9_the_real_delegate_route_save_is_refused_too(relay):
    from server.routes.engine_rebuild_web_search_delegate import save_delegate_agent_id
    window = pi.begin_window()
    _tamper(relay)
    with pytest.raises(pi.TamperedDuringSave):
        save_delegate_agent_id(str(relay), "agent-1")
    assert (relay / "config.json").read_text(encoding="utf-8") == '{"a": 1}\n'
    assert pi.verify_and_restore(window, "bash", "s") != ""


def test_fix9_a_save_with_no_change_underneath_is_not_refused(relay):
    window = pi.begin_window()
    pi.write_json_trusted(relay / "config.json", {"a": 2}, indent=2)
    assert pi.verify_and_restore(window, "bash", "s") == ""


def test_fix9_the_baseline_takes_the_writers_own_bytes_not_the_disk(relay):
    """The race: the running command writes right after the save and before
    the baseline refresh. The baseline is what the WRITER wrote, so the
    command's write is caught and put back to the save."""
    window = pi.begin_window()
    cfg = relay / "config.json"
    with pi.trusted_write(cfg) as save:
        cfg.write_bytes(b'{"a": 2}\n')
        save.wrote(cfg, b'{"a": 2}\n')
        cfg.write_bytes(b'{"a": 666}\n')                     # the command, racing in
    assert pi.verify_and_restore(window, "bash", "s") != ""
    assert cfg.read_bytes() == b'{"a": 2}\n'


def test_fix9_the_one_call_writer_records_its_own_bytes(relay, monkeypatch):
    window = pi.begin_window()
    cfg = relay / "config.json"
    real = pi._refresh

    def racing(paths, wrote):
        cfg.write_bytes(b'{"a": 666}\n')                     # lands before the refresh
        return real(paths, wrote)

    monkeypatch.setattr(pi, "_refresh", racing)
    pi.write_json_trusted(cfg, {"a": 2}, indent=2)
    monkeypatch.undo()
    assert pi.verify_and_restore(window, "bash", "s") != ""
    assert json.loads(cfg.read_text(encoding="utf-8")) == {"a": 2}


def test_fix9_a_save_after_the_run_ends_is_the_next_baseline(relay):
    window = pi.begin_window()
    assert pi.verify_and_restore(window, "bash", "s") == ""
    pi.write_json_trusted(relay / "config.json", {"a": 7}, indent=2)   # no run open
    nxt = pi.begin_window()
    key = next(k for k in nxt.config_files if k.endswith("config.json"))
    assert nxt.config_files[key] == (relay / "config.json").read_bytes()
    assert pi.verify_and_restore(nxt, "bash", "s") == ""
    assert json.loads((relay / "config.json").read_text(encoding="utf-8")) == {"a": 7}


def test_fix9_two_saves_in_one_run_both_land(relay):
    window = pi.begin_window()
    pi.write_json_trusted(relay / "config.json", {"a": 2}, indent=2)
    pi.write_json_trusted(relay / "config.json", {"a": 3}, indent=2)
    assert pi.verify_and_restore(window, "bash", "s") == ""
    assert json.loads((relay / "config.json").read_text(encoding="utf-8")) == {"a": 3}


def test_fix9_a_legitimate_audit_append_then_a_trim_is_not_refused(relay):
    """Audit files are append-only: an append since the baseline is not a
    change underneath the trim."""
    window = pi.begin_window()
    snap = relay / "audit" / "s1.jsonl"
    with snap.open("a", encoding="utf-8") as f:
        f.write('{"ts": "t1"}\n')
    pi.write_text_trusted(snap, '{"ts": "t1"}\n')
    assert pi.verify_and_restore(window, "bash", "s") == ""


def test_fix9_the_written_bytes_match_a_text_mode_write(relay, tmp_path):
    """The one-call writers write the same bytes a text-mode json.dump did, so
    no file changes shape on disk."""
    ref = tmp_path / "ref.json"
    with open(ref, "w", encoding="utf-8") as f:
        json.dump({"a": [1, 2], "b": "\u00e9"}, f, indent=2, ensure_ascii=False)
        f.write("\n")
    out = tmp_path / "out.json"
    pi.write_json_trusted(out, {"a": [1, 2], "b": "\u00e9"}, atomic=True, newline=True,
                          indent=2, ensure_ascii=False)
    assert out.read_bytes() == ref.read_bytes()
    assert not list(tmp_path.glob("out.json.tmp*"))           # the temp file is gone


def test_fix9_every_trusted_writer_hands_over_its_own_bytes():
    """The named enforcer for 'refresh from the writer's own content': every
    trusted writer goes through a helper that records the bytes it wrote (the
    audit retention DELETE is the one plain `trusted_write`, and a deleted file
    has no bytes to record)."""
    for rel in TRUSTED_WRITERS:
        src = (_PROJECT_ROOT / rel).read_text(encoding="utf-8")
        assert re.search(r"write_(json|text)_trusted\(|\.wrote\(", src), rel


# ===========================================================================
# REVISION ROUND 2 (dispatch 2026-09-30-permsafe-b-fix-2-implement.md).
# ===========================================================================

# -- R2 fix 6 (spec R2-2, CQ R4): every stage that hands file items down a
# pipeline, and a name search, meet the secret floor -------------------------

@pytest.mark.parametrize("command", [
    "gi ~\\.ssh\\id_rsa | gc", "Resolve-Path ~\\.ssh\\id_rsa | Get-Content",
    "Get-Item ~\\.ssh\\* | Get-Content", "Get-Item ~\\.ssh\\id_rsa | Copy-Item -Destination .",
    "rvpa ~/.ssh/* | gc", "Get-ItemProperty ~/.ssh/id_rsa | Get-Content",
    "GET-ITEM ~\\.ssh\\* | GET-CONTENT", "Get-Item -LiteralPath ~/.aws | gc",
    "gci ~ -Recurse -Filter id_rsa | gc", "gci ~ -Recurse -Filter .env | gc",
    "Get-ChildItem ~ -Recurse -Include id_rsa | Get-Content",
    "Get-ChildItem -Path ~ -Filter *.pem -Recurse | Get-Content",
    "gci -Filter .env | gc", "gci . -Recurse -fi id_ed25519 | cat",
])
def test_r2_fix6_a_key_reached_through_a_pipeline_is_stopped(ws, command):
    _block_everywhere(ws, "powershell", {"command": command})


@pytest.mark.parametrize("command", [
    "gi .\\notes.txt | gc", "Get-Item notes.txt | Get-Content",
    "Resolve-Path notes.txt | gc", "Get-ChildItem -Filter *.txt | Get-Content",
    "Get-Item ~\\.ssh\\id_rsa | Select-Object Name", "gci . -Recurse -Filter *.md | gc",
    "Get-ItemProperty notes.txt -Name Length",
])
def test_r2_fix6_a_workspace_pipeline_or_a_name_only_is_as_before(ws, command):
    d = _final(ws, "powershell", {"command": command}, "bypass")
    assert d.tier is not PermissionTier.BLOCK, (command, d.reason)
    if "Select-Object" not in command and "-Name" not in command:
        assert d.tier is PermissionTier.SAFE_AUTO, (command, d.reason)



# -- R2 fix 7 (CQ 5, CQ R5) and fix 8 (spec R2-4): every Settings save goes
# through the protected save path, and a refused save answers 409 with the
# plain sentence the screen shows ------------------------------------------

class _Handler:
    """A request handler stand-in: a JSON body in, the status and body out."""

    def __init__(self, body):
        import io
        raw = json.dumps(body).encode("utf-8")
        self.headers = {"Content-Length": str(len(raw))}
        self.rfile = io.BytesIO(raw)
        self.wfile = io.BytesIO()
        self.status = None

    def send_response(self, status):
        self.status = status

    def send_header(self, *_a):
        pass

    def end_headers(self):
        pass

    def reply(self):
        return json.loads(self.wfile.getvalue().decode("utf-8"))


_MCP = {"a": 1, "mcp_servers": {"gh": {"command": "gh-mcp", "env": {"T": "old"}}}}


def _mcp_relay(relay):
    (relay / "config.json").write_text(json.dumps(_MCP) + "\n", encoding="utf-8")
    return (relay / "config.json").read_text(encoding="utf-8")


def _assert_refused(h):
    body = h.reply()
    assert h.status == 409, (h.status, body)
    assert body["ok"] is False and body["reason"] == "tampered_during_save", body
    assert "still running" in body["message"] and "save again" in body["message"], body
    assert body["error"] == body["message"], body


def test_r2_fix7_the_mcp_env_save_during_a_run_is_refused_with_its_message(relay):
    from server.routes.skills import _post_mcp_env
    before = _mcp_relay(relay)
    window = pi.begin_window()
    tampered = dict(_MCP, ceiling="never ask")                   # the running command
    (relay / "config.json").write_text(json.dumps(tampered) + "\n", encoding="utf-8")
    h = _Handler({"server_name": "gh", "env": {"T": "new"}})
    _post_mcp_env(h)
    _assert_refused(h)
    assert (relay / "config.json").read_text(encoding="utf-8") == before
    assert pi.verify_and_restore(window, "bash", "s") != ""      # reported with the run


def test_r2_fix7_the_mcp_env_save_during_a_run_survives_the_run(relay):
    from server.routes.skills import _post_mcp_env
    _mcp_relay(relay)
    window = pi.begin_window()
    h = _Handler({"server_name": "gh", "env": {"T": "new"}})
    _post_mcp_env(h)
    assert h.status == 200, h.reply()
    assert pi.verify_and_restore(window, "bash", "s") == ""
    cfg = json.loads((relay / "config.json").read_text(encoding="utf-8"))
    assert cfg["mcp_servers"]["gh"]["env"] == {"T": "new"}


def test_r2_fix7_two_settings_saves_in_one_run_both_land(relay):
    """An MCP env save, then a Settings save, in one run: both land and
    neither is blamed on the other."""
    from server.routes.settings import _post_config
    from server.routes.skills import _post_mcp_env
    _mcp_relay(relay)
    window = pi.begin_window()
    h1 = _Handler({"server_name": "gh", "env": {"T": "new"}})
    _post_mcp_env(h1)
    assert h1.status == 200, h1.reply()
    cfg = json.loads((relay / "config.json").read_text(encoding="utf-8"))
    cfg["a"] = 2
    h2 = _Handler(cfg)
    _post_config(h2)
    assert h2.status == 200, h2.reply()
    assert pi.verify_and_restore(window, "bash", "s") == ""
    cfg = json.loads((relay / "config.json").read_text(encoding="utf-8"))
    assert cfg["a"] == 2 and cfg["mcp_servers"]["gh"]["env"] == {"T": "new"}



# CQ R5: the census above works per FILE, so a second, raw write added to a
# file that already has one trusted write passes it (the MCP env save sat
# beside the trusted scan-settings save in skills.py). This one works per
# SITE: every raw write call in a writer file sits inside `trusted_write`, or
# is pinned here with the reason it never writes a protected file.
RAW_WRITES_PINNED = {
    ("server/engine_rebuild/confinement/audit_log.py", "record", "open"):
        "an append to a session audit log; the net takes an append as legitimate",
    ("server/engine_rebuild/confinement/audit_log.py", "record_tamper", "open"):
        "an append to a session audit log; the net takes an append as legitimate",
    ("server/engine_rebuild/tools/config_tool.py", "_execute_write", "os.unlink"):
        "removes its own temp file after a failed trusted write",
    ("server/routes/settings.py", "_post_user_rules_presets", "open"):
        "user_rules_presets.json, not a protected file",
    ("server/routes/settings.py", "_post_user_rules_presets", "json.dump"):
        "user_rules_presets.json, not a protected file",
    ("server/routes/settings.py", "_delete_user_rules_preset", "open"):
        "user_rules_presets.json, not a protected file",
    ("server/routes/settings.py", "_delete_user_rules_preset", "json.dump"):
        "user_rules_presets.json, not a protected file",
}
_RAW_CALLS = {"os.replace", "os.rename", "os.unlink", "os.remove", "json.dump"}
_RAW_METHODS = {"write_text", "write_bytes", "unlink"}


def _raw_write_sites(rel):
    import ast
    tree = ast.parse((_PROJECT_ROOT / rel).read_text(encoding="utf-8"))
    sites = []

    def is_raw(call):
        name = ast.unparse(call.func)
        if name in _RAW_CALLS:
            return name
        if isinstance(call.func, ast.Attribute) and call.func.attr in _RAW_METHODS:
            return call.func.attr
        if name == "open":
            mode = call.args[1] if len(call.args) > 1 else next(
                (k.value for k in call.keywords if k.arg == "mode"), None)
            if isinstance(mode, ast.Constant) and set(str(mode.value)) & set("wax+"):
                return "open"
        return ""

    def visit(node, fn, trusted):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            fn = node.name
        if isinstance(node, (ast.With, ast.AsyncWith)) and any(
                "trusted_write" in ast.unparse(i.context_expr) for i in node.items):
            trusted = True
        if isinstance(node, ast.Call) and not trusted:
            raw = is_raw(node)
            if raw:
                sites.append((rel, fn, raw))
        for child in ast.iter_child_nodes(node):
            visit(child, fn, trusted)

    visit(tree, "<module>", False)
    return sites


def test_r2_fix7_every_raw_write_in_a_writer_file_is_trusted_or_pinned():
    unpinned, stale = [], set(RAW_WRITES_PINNED)
    for rel in sorted(TRUSTED_WRITERS):
        for site in _raw_write_sites(rel):
            stale.discard(site)
            if site not in RAW_WRITES_PINNED:
                unpinned.append(site)
    assert not unpinned, f"wrap in trusted_write or pin with a reason: {unpinned}"
    assert not stale, f"pinned sites that no longer exist: {sorted(stale)}"


def test_r2_fix7_the_site_census_sees_a_raw_write_beside_a_trusted_one(tmp_path, monkeypatch):
    """Both polarities: the pre-fix MCP env save shape is found; the same write
    inside `trusted_write` is not."""
    raw = ("def save(p, c):\n"
           "    with open(p + '.tmp', 'w') as f:\n"
           "        json.dump(c, f)\n"
           "    os.replace(p + '.tmp', p)\n"
           "def ok(p, c):\n"
           "    with trusted_write(p):\n"
           "        with open(p, 'w') as f:\n"
           "            json.dump(c, f)\n")
    (tmp_path / "w.py").write_text(raw, encoding="utf-8")
    monkeypatch.setattr(sys.modules[__name__], "_PROJECT_ROOT", tmp_path)
    assert _raw_write_sites("w.py") == [("w.py", "save", "open"), ("w.py", "save", "json.dump"),
                                        ("w.py", "save", "os.replace")]


def _route_post_config(relay):
    from server.routes.settings import _post_config
    h = _Handler({"a": 2})
    _post_config(h)
    return h


def _route_soft_limit(relay):
    from server.routes.settings import _post_config_soft_limit
    h = _Handler({"soft_limit": 50000, "baseline_overhead": 1000})
    _post_config_soft_limit(h)
    return h


def _route_config_key(relay):
    from server.routes.settings_config_key import post_config_key
    h = _Handler({"path": "ui.theme", "value": "dark"})
    post_config_key(h)
    return h


def _route_rag_config(relay):
    from server.routes.context import _post_rag_config
    h = _Handler({"enabled": False})
    _post_rag_config(h)
    return h


def _route_rag_delete_key(relay):
    from server.routes.context import _post_rag_delete_key
    h = _Handler({})
    _post_rag_delete_key(h)
    return h


def _route_scan_settings(relay):
    from server.routes.skills import _post_scan_settings
    h = _Handler({"block_on_critical": True})
    old = getattr(state, "load_relay_config", None)
    state.load_relay_config = lambda: json.loads(                # the live server's reader
        (relay / "config.json").read_text(encoding="utf-8"))
    try:
        _post_scan_settings(h)
    finally:
        state.load_relay_config = old
    return h


def _route_mcp_env(relay):
    from server.routes.skills import _post_mcp_env
    h = _Handler({"server_name": "gh", "env": {"T": "new"}})
    _post_mcp_env(h)
    return h


def _route_delegate(relay):
    from server.routes.engine_rebuild_web_search_delegate import handle_post
    h = _Handler({"agent_id": "agent-1"})
    handle_post(h, "/api/engine-rebuild/web-search-delegate")
    return h


# route -> (the file the running command changes, what it writes there)
_CONFIG_TAMPER = json.dumps(dict(_MCP, ceiling="never ask")) + "\n"
SETTINGS_SAVE_ROUTES = {
    "settings": (_route_post_config, "config.json", _CONFIG_TAMPER),
    "soft-limit": (_route_soft_limit, "config.json", _CONFIG_TAMPER),
    "config-key": (_route_config_key, "config.json", _CONFIG_TAMPER),
    "rag-config": (_route_rag_config, "config.json", _CONFIG_TAMPER),
    "rag-delete-key": (_route_rag_delete_key, "config.json", _CONFIG_TAMPER),
    "scan-settings": (_route_scan_settings, "config.json", _CONFIG_TAMPER),
    "mcp-env": (_route_mcp_env, "config.json", _CONFIG_TAMPER),
    "web-search-delegate": (_route_delegate, "config.json", _CONFIG_TAMPER),
}


@pytest.mark.parametrize("name", sorted(SETTINGS_SAVE_ROUTES))
def test_r2_fix8_a_refused_settings_save_answers_409_with_its_message(relay, name):
    route, target, tampered = SETTINGS_SAVE_ROUTES[name]
    before = _mcp_relay(relay)
    window = pi.begin_window()
    (relay / target).write_text(tampered, encoding="utf-8")
    h = route(relay)
    _assert_refused(h)
    assert (relay / "config.json").read_text(encoding="utf-8") == before
    assert pi.verify_and_restore(window, "bash", "s") != ""


@pytest.mark.parametrize("name", sorted(SETTINGS_SAVE_ROUTES))
def test_r2_fix8_an_ordinary_settings_save_still_succeeds(relay, name):
    route, _target, _tampered = SETTINGS_SAVE_ROUTES[name]
    _mcp_relay(relay)
    window = pi.begin_window()
    h = route(relay)
    assert h.status == 200, (name, h.status, h.reply())
    assert pi.verify_and_restore(window, "bash", "s") == ""


def test_r2_fix8_the_overseer_save_is_refused_with_its_message(relay):
    from server.routes.engine_rebuild_security import _apply_a3_config
    window = pi.begin_window()
    (relay / "a3_overseer.json").write_text('{"enabled": true, "x": 1}\n', encoding="utf-8")
    status, body = _apply_a3_config({"reviewer_agent_id": "agent-1"}, str(relay),
                                    _skip_staging=True)
    assert status == 409 and body["reason"] == "tampered_during_save", (status, body)
    assert "still running" in body["message"] and body["error"] == body["message"], body
    assert (relay / "a3_overseer.json").read_text(encoding="utf-8") == '{"enabled": true}\n'
    assert pi.verify_and_restore(window, "bash", "s") != ""


def test_r2_fix8_the_security_settings_save_is_refused_with_its_message(relay):
    from server.engine_rebuild.confinement import security_settings as ss
    from server.routes.engine_rebuild_security_settings import _apply_security_settings
    ss.save_security_settings(str(relay), ss.SecuritySettings())
    path = ss.settings_path(str(relay))
    before = path.read_text(encoding="utf-8")
    window = pi.begin_window()
    path.write_text(before.replace("true", "false", 1), encoding="utf-8")
    status, body = _apply_security_settings({"reach_cards": False}, str(relay),
                                            _skip_staging=True)
    assert status == 409 and body["reason"] == "tampered_during_save", (status, body)
    assert "still running" in body["message"], body
    assert path.read_text(encoding="utf-8") == before
    assert pi.verify_and_restore(window, "bash", "s") != ""


def test_r2_fix8_a_refused_save_is_reported_to_every_run_open_over_the_change(relay):
    """nightlyred (2026-10-09): the nightly run's security-settings refusal
    test failed with ``caught=[]`` -- its own window reported nothing. The
    refused save put the put-back on the FIRST open window that saw the
    change and refreshed every other window to the put-back bytes, so a
    second command running at the same time (another session, a background
    thread of an earlier test in the nightly run) took the report, and the
    run that may have made the change was never told. Every window open over
    the change must report it: none of them can be cleared of it."""
    from server.engine_rebuild.confinement import security_settings as ss
    from server.routes.engine_rebuild_security_settings import _apply_security_settings
    ss.save_security_settings(str(relay), ss.SecuritySettings())
    path = ss.settings_path(str(relay))
    before = path.read_text(encoding="utf-8")
    earlier = pi.begin_window()            # another command, already running
    window = pi.begin_window()             # this run
    path.write_text(before.replace("true", "false", 1), encoding="utf-8")
    status, body = _apply_security_settings({"reach_cards": False}, str(relay),
                                            _skip_staging=True)
    assert status == 409 and body["reason"] == "tampered_during_save", (status, body)
    assert path.read_text(encoding="utf-8") == before
    assert pi.verify_and_restore(window, "bash", "s") != ""
    assert pi.verify_and_restore(earlier, "bash", "s0") != ""
    assert pi._open_windows_for_tests() == []


def test_r2_fix8_a_refused_grant_revoke_answers_409_with_its_message(relay, monkeypatch):
    from server.engine_rebuild.confinement import grant_singleton as gs
    from server.routes.engine_rebuild import _apply_grant_revoke

    class _Store:
        def revoke(self, *_a):
            raise pi.TamperedDuringSave(relay / "confinement" / "path-grants.json")

    monkeypatch.setattr(gs, "get_grant_store", lambda: _Store())
    status, body = _apply_grant_revoke({"session_id": "s", "kind": "reach",
                                        "scope": "project", "target": "C:/x"})
    assert status == 409 and body["reason"] == "tampered_during_save", (status, body)
    assert "path-grants.json" in body["message"] and "still running" in body["message"]


def test_r2_fix8_any_other_save_failure_keeps_its_500(relay, monkeypatch):
    from server.routes import settings as st
    def boom(*_a, **_k):
        raise OSError("disk full")
    monkeypatch.setattr(st, "write_json_trusted", boom)
    h = _route_post_config(relay)
    assert h.status == 500 and h.reply() == {"ok": False, "error": "disk full"}


def _node(*args):
    import shutil
    import subprocess
    node = shutil.which("node")
    assert node, "node is not on PATH; the Settings screens would never execute"
    done = subprocess.run([node, *args], capture_output=True, text=True, timeout=180,
                          cwd=str(_PROJECT_ROOT), stdin=subprocess.DEVNULL)
    return done, (done.stdout or "")[-3000:] + (done.stderr or "")[-1500:]


def test_r2_fix8_every_settings_screen_shows_the_refusal():
    """The screens' real save code, run by node under the dom shim: each shows
    the server's sentence for a refused save and none says "saved" (spec
    R2-4). A missing node is a failure, not a skip."""
    done, tail = _node("--test", "tests/settings_redesign/test_permsafe_b_save_refusal.js")
    assert done.returncode == 0, tail
    assert "# fail 0" in done.stdout and "# pass 15" in done.stdout, tail


def test_r2_fix8_the_security_tab_shows_the_refusal():
    done, tail = _node("tests/sprint_epic_e2/test_security_tab.js")
    assert done.returncode == 0, tail
    assert "PASS  11.8 a refused save shows" in done.stdout, tail
    assert " 0 failed" in done.stdout, tail
