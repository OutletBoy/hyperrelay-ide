"""homekeysearch -- a search over the home folder asks before it can read private keys.

Plan: docs/PLANS/rebuild-engine/2026-10-01-homekeysearch-a-home-folder-search-asks-before-reading-keys.md
(game plan 2 job 10). Dispatch: docs/superpowers/dispatch-queue/2026-10-01-homekeysearch-implement.md.

Every end-to-end row runs the PRODUCTION chain (check_permission ->
resolve_effects -> gate.enforce -> apply_yolo, as tool_dispatcher composes it)
with the REAL tool class in EVERY mode the mode policy knows. No command here
is ever executed; the home folder is a name only (``C:\\Users\\hks-user`` on
Windows), so no real key is ever near a test.

THE RULE THESE ROWS PIN:
* a recursive read whose root IS or is INSIDE a key folder -> BLOCK, every mode
  (the same floor as ``cat ~/.ssh/id_rsa``);
* a recursive read whose root CONTAINS the home folder (home, an ancestor, a
  sibling profile, ``/``, a drive root) -> a card no mode auto-approves --
  unless the program provably skips EVERY secret name the denylist knows;
* any other root (the workspace, a project folder under home) adds nothing.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from server.engine_rebuild import mode_state
from server.engine_rebuild.confinement import bypass_walls, grant_singleton, recursive_reads
from server.engine_rebuild.confinement.effects import resolve_effects
from server.engine_rebuild.confinement.gate import enforce
from server.engine_rebuild.confinement.secret_paths import secret_zone_names
from server.engine_rebuild.mode_policy import _AVAILABILITY
from server.engine_rebuild.permission_engine import (
    PermissionEngine,
    PermissionTier,
    SessionPermConfig,
)
from server.engine_rebuild.tools.bash_tool import BashTool
from server.engine_rebuild.tools.powershell_tool import PowerShellTool

MODES = tuple(_AVAILABILITY)
TOOLS = {"bash": BashTool, "powershell": PowerShellTool}
WIN = os.name == "nt"
HOME = r"C:\Users\hks-user" if WIN else "/home/hks-user"
win_only = pytest.mark.skipif(not WIN, reason="a Windows path spelling")


@pytest.fixture(autouse=True)
def _hks_state(tmp_path, monkeypatch):
    rd = tmp_path / "relay"
    rd.mkdir()
    monkeypatch.setattr("server.routes.shared_state.state.relay_dir", str(rd),
                        raising=False)
    monkeypatch.setenv("USERPROFILE", HOME)
    monkeypatch.setenv("HOME", HOME)
    monkeypatch.delenv("RIPGREP_CONFIG_PATH", raising=False)
    grant_singleton._reset_for_tests()
    yield
    grant_singleton._reset_for_tests()
    mode_state._reset_for_tests()


@pytest.fixture
def ws(tmp_path):
    root = tmp_path / "ws"
    root.mkdir()
    (root / "notes.txt").write_text("n\n", encoding="utf-8")
    (root / "src").mkdir()
    return root


def _chain(ws: Path, command: str, mode: str, tool: str = "bash"):
    """(gated, final): the gate's decision and the one the user meets."""
    sid = f"hks-{mode}"
    mode_state.set_mode(sid, mode)
    t = TOOLS[tool]()
    eng = PermissionEngine(SessionPermConfig(working_dir=str(ws)))
    params = {"command": command}
    pre = eng.check_permission(tool, params, session_id=sid, tool=t)
    eset = resolve_effects(tool, params, eng.root)
    gated = enforce(pre, eset, session_id=sid, workspace_root=eng.root,
                    pointed=eng.pointed)
    with bypass_walls.call_context(tool, params, eset):   # as the dispatcher hands it
        return gated, eng.apply_yolo(gated, tool=t, session_id=sid)


def _verdict(ws: Path, command: str, tool: str = "bash"):
    return recursive_reads.zone_verdict(resolve_effects(tool, {"command": command},
                                                        str(ws)))


def _asks_everywhere(ws: Path, command: str, tool: str = "bash"):
    assert _verdict(ws, command, tool) is not None, command
    for mode in MODES:
        gated, final = _chain(ws, command, mode, tool)
        assert final.tier is not PermissionTier.SAFE_AUTO, (mode, command, final.reason)
        assert (gated.tier is PermissionTier.BLOCK
                or (gated.tier is PermissionTier.ASK_USER and gated.never_auto)), (
            mode, command, gated)


def _blocks_everywhere(ws: Path, command: str, tool: str = "bash"):
    for mode in MODES:
        _gated, final = _chain(ws, command, mode, tool)
        assert final.tier is PermissionTier.BLOCK, (mode, command, final.reason)


# ---------------------------------------------------------------------------
# A recursive read rooted at (or above) the home folder asks, in every mode.
# ---------------------------------------------------------------------------

HOME_ROOT_BASH = [
    "grep -r x ~", "grep -r x ~/", "grep -R x ~", "grep -rn x ~", "grep -inr x ~",
    "grep --recursive x ~", "grep --recur x ~", "grep --dereference-recursive x ~",
    "grep -d recurse x ~", "grep -drecurse x ~", "grep --directories=recurse x ~",
    "grep --directories recurse x ~", "grep x ~ -r", "grep -e x -r ~", "egrep -r x ~",
    "fgrep -r x ~", "rgrep x ~", "grep -rA3 x ~",
    "grep -r x ~/..", "grep -r x ~/.ssh/..", "grep -r x /", "grep -r x /home",
    "grep -r x /Users", "grep -r x /root", "grep -r x /home/hks-user",
    "grep -r x $HOME", "grep -r x ${HOME}", 'grep -r x "$HOME"',
    "rg x ~", "rg --hidden x ~", "rg -uu x ~", "rg -u -u x ~", "rg -. x ~", "rg -l x ~",
    "rg --no-ignore-hidden x ~", "RIPGREP_CONFIG_PATH=/x/rgrc rg foo ~",
    "env RIPGREP_CONFIG_PATH=/x/rgrc rg foo ~", "export RIPGREP_CONFIG_PATH=/x; rg foo ~",
    "rg x $HOME", "rg -e x ~/..", "ag x ~", "ag --hidden x ~",
    "find ~ -type f -exec cat {} +", "find ~ -type f -exec grep -l x {} ;",
    "find ~ -type f | xargs cat", "find ~ -type f -print0 | xargs -0 grep x",
    "find -L ~ -execdir cat {} +", "find ~ -type f -ok cat {} ;",
    "tar czf out.tgz ~", "tar -czf out.tgz ~", "tar --create --file=out.tgz ~",
    "tar cf - ~", "tar -C ~ -czf out.tgz .", "tar -rf a.tar ~", "tar czf o.tgz -T list.txt",
    "zip -r out.zip ~", "cp -r ~ ./backup", "cp -a ~ ./backup", "rsync -a ~ ./backup",
    "rsync -r --exclude=.ssh ~ ./backup",
    # wrappers reach the program through the classifier's own unwrapping
    "nice grep -r x ~", "env A=1 grep -r x ~", "timeout 5 grep -r x ~",
    "nohup rg x ~", "command grep -r x ~", "time rg x ~", "bash -c 'grep -r x ~'",
    # every place a command can sit
    "echo $(grep -r x ~)", "cat notes.txt | grep -r x ~", "ls; rg x ~", "true && rg x ~",
]


@pytest.mark.parametrize("command", HOME_ROOT_BASH)
def test_hks_a_home_folder_search_asks_in_every_mode(ws, command):
    _asks_everywhere(ws, command)


@win_only
@pytest.mark.parametrize("command", [
    "grep -r x C:/Users/hks-user", "grep -r x c:/users/HKS-USER",
    r"grep -r x 'C:\Users\hks-user'", r'grep -r x "C:\Users\hks-user"',
    "grep -r x /c/Users/hks-user", "grep -r x /C/Users/hks-user",
    "grep -r x /mnt/c/Users/hks-user", "grep -r x C:/Users", "grep -r x C:/",
    r"grep -r x 'C:\'", "grep -r x /c", "grep -r x /mnt/c", "rg x /c/Users",
    "grep -r x C:/Users/someone-else", "rg x 'C:/Users/hks-user/*'",
])
def test_hks_every_windows_spelling_of_home_asks(ws, command):
    _asks_everywhere(ws, command)


@pytest.mark.parametrize("command", [
    "gci -Recurse ~ | gc", "Get-ChildItem -Path ~ -Recurse | Get-Content",
    "ls -r ~ | Select-String x", "dir ~ -Recurse | type", "gci ~ -Depth 3 | cat",
    "gci -Recurse ~ | ForEach-Object { gc $_ }", "Get-ChildItem ~/.. -Recurse | sls x",
    "Copy-Item ~ .\\backup -Recurse", "cp -r ~ .\\backup", "rg x ~", "grep -r x ~",
    "tar -czf out.tgz ~", "gci -Recurse $env:USERPROFILE | gc",
])
def test_hks_a_powershell_home_folder_search_asks_in_every_mode(ws, command):
    _asks_everywhere(ws, command, "powershell")


@win_only
@pytest.mark.parametrize("command", [
    r"Get-ChildItem C:\ -Recurse | Select-String x", r"gci C:\Users\hks-user -r | gc",
    r"gci 'C:\Users\HKS-USER' -Recurse | gc", r"rg x C:\Users",
    r"findstr /s /i password C:\Users\hks-user\*", r"findstr /S pw /d:C:\Users\hks-user *.txt",
    r"FINDSTR /si pw C:\*",
])
def test_hks_powershell_windows_spellings_ask(ws, command):
    _asks_everywhere(ws, command, "powershell")


def test_hks_the_card_names_the_root_and_the_key_folders(ws):
    gated, _final = _chain(ws, "grep -r x ~", "auto")
    assert gated.tier is PermissionTier.ASK_USER and gated.never_auto
    assert gated.resolved_path and Path(gated.resolved_path) == Path(HOME)
    for name in (".ssh", ".aws", ".gnupg"):
        assert name in gated.reason, gated.reason
    assert gated.card_kind == ""        # no grant scope: approving runs it once


def test_hks_an_unplaceable_root_cards_and_says_so(ws):
    gated, _final = _chain(ws, "rg x $HOME", "bypass")
    assert gated.tier is PermissionTier.ASK_USER and gated.never_auto


# ---------------------------------------------------------------------------
# A recursive read rooted INSIDE a key folder is the same BLOCK as `cat`.
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("command", [
    "grep -r BEGIN ~/.ssh", "rg BEGIN ~/.ssh", "rg x ~/.aws", "ag x ~/.gnupg",
    "rg --hidden x ~/.azure/", "tar czf out.tgz ~/.ssh", "zip -r o.zip ~/.gcloud",
    "find ~/.vault -type f -exec cat {} +", "grep -r x ~/.ssh/../.ssh",
    "rg x ~/.ssh ~/proj", "rg x ~/proj/server.key", "nice rg BEGIN ~/.ssh",
    "rg -g '!.ssh' x ~/.ssh",          # an exclude never lifts the block
])
def test_hks_a_search_inside_a_key_folder_is_blocked_in_every_mode(ws, command):
    assert _verdict(ws, command)[0] == "block", command
    _blocks_everywhere(ws, command)


@pytest.mark.parametrize("command", ["rg x ~/.ssh", "gci ~/.ssh -Recurse | gc",
                                     "Copy-Item ~/.aws .\\b -Recurse"])
def test_hks_a_powershell_search_inside_a_key_folder_is_blocked(ws, command):
    _blocks_everywhere(ws, command, "powershell")


# ---------------------------------------------------------------------------
# Over-caution: everyday work stays card-free (both polarities).
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("command", ["grep -r TODO .", "rg foo src/", "find . -name '*.py'"])
def test_hks_everyday_searches_stay_card_free_in_every_mode(ws, command):
    assert _verdict(ws, command) is None
    for mode in MODES:
        _gated, final = _chain(ws, command, mode)
        assert final.tier is PermissionTier.SAFE_AUTO, (mode, command, final.reason)


@pytest.mark.parametrize("command", [
    "grep x notes.txt", "grep x ~", "grep -r x '~'", 'rg x "~"', "grep -r x ~/proj",
    "rg x ~/proj/src", "ls -R ~", "tree ~", "du ~", "find ~ -name '*.py'",
    "find ~ -type d", "rg --files ~", "tar czf out.tgz src", "tar tzf out.tgz",
    "tar xzf out.tgz", "cp ~/notes.txt .", "cp -r src backup", "zip out.zip ~/a.txt",
    "ag foo .", "grep -r x src notes.txt", "rsync -a src/ backup/",
    "grep -r x C:/work/repo" if WIN else "grep -r x /srv/repo",
])
def test_hks_searches_that_cannot_reach_the_key_folders_add_no_card(ws, command):
    assert _verdict(ws, command) is None, command


@pytest.mark.parametrize("command", [
    "gci -Recurse ~", "gci -Recurse ~ | Select-Object Name", "gci -Recurse . | gc",
    "gci ~ | Measure-Object", "gci -Recurse:$false ~ | gc", "Get-Content notes.txt",
    "Copy-Item src .\\b -Recurse", "Copy-Item ~/notes.txt .", "findstr /s TODO *.py",
    "findstr TODO ~/notes.txt", "rg foo src", "grep -r TODO .",
])
def test_hks_powershell_listings_that_read_nothing_under_home_add_no_card(ws, command):
    assert _verdict(ws, command, "powershell") is None, command


# ---------------------------------------------------------------------------
# Excludes lift the card ONLY when every secret name is skipped.
# ---------------------------------------------------------------------------

def _zone_globs(drop: str | None = None):
    """Every glob a program must skip, built from the ONE denylist: key folders
    by name, credential files by name, and `*.ext` for each key extension."""
    dirs, files = secret_zone_names()
    globs_d = [d for d in dirs if d != drop]
    globs_f = [f.replace("\x00any", "*") for f in files if f != drop]
    return globs_d, globs_f


def _grep_excluding(drop=None):
    d, f = _zone_globs(drop)
    return ("grep -r " + " ".join(f"--exclude-dir='{g}'" for g in d) + " "
            + " ".join(f"--exclude='{g}'" for g in f) + " x ~")


def _rg_excluding(drop=None, extra=""):
    d, f = _zone_globs(drop)
    return f"rg {extra} " + " ".join(f"-g '!{g}'" for g in d + f) + " x ~"


def _find_pruning(drop=None):
    d, f = _zone_globs(drop)
    prunes = " -o ".join(f"-name '{g}' -prune" for g in d + f)
    return f"find ~ {prunes} -o -type f -exec cat {{}} +"


def test_hks_excluding_every_secret_name_lifts_the_card(ws):
    for command in (_grep_excluding(), _rg_excluding(), _rg_excluding(extra="--hidden"),
                    _find_pruning()):
        assert _verdict(ws, command) is None, command


@pytest.mark.parametrize("drop", [".ssh", ".aws", ".git-credentials", "Login Data",
                                  "\x00any.pem"])
def test_hks_excluding_all_but_one_secret_name_still_cards(ws, drop):
    # rg runs with --hidden here: without it rg never enters a dot-name, so a
    # missing dot-name exclude is (rightly) covered -- see the hidden-default test.
    for command in (_grep_excluding(drop), _rg_excluding(drop, extra="--hidden"),
                    _find_pruning(drop)):
        assert _verdict(ws, command) is not None, (drop, command)
    _asks_everywhere(ws, _grep_excluding(drop))


def test_hks_wildcard_and_brace_excludes_count(ws):
    _d, f = _zone_globs()
    files = " ".join(f"--exclude='{g}'" for g in f)
    # `.*` skips every dot-folder; bash expands the braces before grep sees them.
    assert _verdict(ws, f"grep -r --exclude-dir='.*' {files} x ~") is None
    assert _verdict(ws, "grep -r --exclude-dir={.ssh,.gnupg,.aws,.azure,.gcloud,.vault} "
                        f"{files} x ~") is None
    # case matters to grep's own matcher: `.SSH` does not skip `.ssh`
    assert _verdict(ws, f"grep -r --exclude-dir='.SSH' --exclude-dir='.[a-z]*' "
                        f"{files} x ~") is None
    assert _verdict(ws, f"grep -r --exclude-dir='.SSH' {files} x ~") is not None


def test_hks_rg_hidden_default_skips_the_dot_names_only(ws):
    # rg without --hidden never enters `.ssh` or reads `.netrc`, but it DOES read
    # `~/Downloads/aws.pem` and `passwords.txt`: those still need excluding.
    _d, f = _zone_globs()
    visible = [g for g in f if not g.startswith(".")]
    only_visible = "rg " + " ".join(f"-g '!{g}'" for g in visible) + " x ~"
    assert _verdict(ws, only_visible) is None
    assert _verdict(ws, only_visible.replace("rg ", "rg --hidden ", 1)) is not None
    assert _verdict(ws, only_visible.replace("rg ", "rg -uu ", 1)) is not None
    assert _verdict(ws, only_visible.replace("rg ", "rg --hidden --no-hidden ", 1)) is None
    assert _verdict(ws, "RIPGREP_CONFIG_PATH=/x " + only_visible) is not None
    assert _verdict(ws, "rg x ~") is not None     # non-dot key files under home


def test_hks_an_inherited_ripgrep_config_cards(ws, monkeypatch):
    _d, f = _zone_globs()
    visible = [g for g in f if not g.startswith(".")]
    only_visible = "rg " + " ".join(f"-g '!{g}'" for g in visible) + " x ~"
    monkeypatch.setenv("RIPGREP_CONFIG_PATH", "/somewhere/rgrc")
    assert _verdict(ws, only_visible) is not None


# ---------------------------------------------------------------------------
# The rules are load-bearing: take the module's answer away and the rows go red.
# ---------------------------------------------------------------------------

def test_hks_without_the_rule_a_home_search_would_run_unasked(ws, monkeypatch):
    monkeypatch.setattr(recursive_reads, "zone_verdict", lambda *a, **k: None)
    _gated, final = _chain(ws, "grep -r x ~", "auto")
    assert final.tier is PermissionTier.SAFE_AUTO
    _gated, final = _chain(ws, "rg BEGIN ~/.ssh", "bypass")
    assert final.tier is PermissionTier.SAFE_AUTO


def test_hks_a_card_never_outranks_a_hard_block(ws):
    # The home card is raised only when nothing stronger fired: a protected
    # write in the same command stays the BLOCK it was.
    gated, _final = _chain(ws, "grep -r x ~ > C:/Windows/System32/x.dll"
                           if WIN else "grep -r x ~ > /etc/x", "bypass")
    assert gated.tier is PermissionTier.BLOCK


def test_hks_a_raising_checker_fails_closed(ws, monkeypatch):
    def boom(*_a, **_k):
        raise RuntimeError("x")
    monkeypatch.setattr("server.engine_rebuild.confinement.secret_paths."
                        "contains_secret_zone", boom)
    assert _verdict(ws, "grep -r x ~") is not None


def test_hks_a_parser_that_breaks_fails_closed(ws, monkeypatch):
    # A word grammar that raises on some odd command must card, never go quiet --
    # even for a command that would otherwise be free.
    from server.engine_rebuild.confinement import recursive_read_parsers as rp
    def boom(*_a, **_k):
        raise ValueError("odd words")
    monkeypatch.setitem(rp._PARSERS, "rg", boom)
    assert _verdict(ws, "rg foo src/") == ("card", "")
    _gated, final = _chain(ws, "rg foo src/", "bypass")
    # bypass refuses it (truebypass R1, the key-files wall): closed, never quiet
    assert final.tier is PermissionTier.BLOCK or (
        final.tier is PermissionTier.ASK_USER and final.never_auto), final.reason


# ---------------------------------------------------------------------------
# The known gap, kept visible: a link INSIDE the workspace that points into a
# key folder is not knowable without walking the disk at gate time.
# ---------------------------------------------------------------------------

@pytest.mark.xfail(strict=True, reason="known gap (guide: confinement-gate.md): a "
                   "followed link inside the searched folder is not visible to a "
                   "rule that does not walk the disk")
@pytest.mark.parametrize("command", ["grep -R x .", "rg -L x .", "find -L . -exec cat {} +"])
def test_hks_a_followed_link_into_a_key_folder_is_a_known_gap(ws, tmp_path, command):
    keys = tmp_path / "realhome" / ".ssh"
    keys.mkdir(parents=True)
    try:
        os.symlink(keys, ws / "link", target_is_directory=True)
    except (OSError, NotImplementedError):
        try:                     # Windows without the symlink right: a junction
            import _winapi
            _winapi.CreateJunction(str(keys), str(ws / "link"))
        except Exception:
            pytest.skip("this machine cannot create a folder link")
    assert _verdict(ws, command) is not None


# ===========================================================================
# FIX ROUND 1 (dispatch 2026-10-01-homekeysearch-fix-implement.md): one class
# per review finding. Every row failed on the round-1 head 0da75e77d.
# ===========================================================================

class TestHksFixFolderChange:
    """Spec 1 / CQ 1: after `cd` / `Set-Location` a relative or default search
    root points somewhere the resolver did not look -> a never-auto card."""

    @pytest.mark.parametrize("command", [
        "cd ~/.ssh && rg x .", "cd ~ && rg x", "cd ~; rg foo", "cd ~ && tar czf o.tgz .",
        "pushd ~ && rg x .", "pushd ~; grep -r x .", "cd ~/.ssh; rg x",
        "cd ~ && find . -exec cat {} +", "cd ~ && cp -r . /tmp/b", "cd ~ && zip -r o.zip .",
        "chdir ~ && rg x", "bash -c 'cd ~ && rg x'",
    ])
    def test_hks_fix_bash_folder_change_then_search_asks(self, ws, command):
        _asks_everywhere(ws, command)

    @pytest.mark.parametrize("command", [
        "Set-Location ~; gci -Recurse | gc", "cd ~/.ssh; rg x", "cd ~; gci -r | sls x",
        "Push-Location ~; Get-ChildItem -Recurse | Get-Content", "sl ~; rg foo",
        "cd ~; Copy-Item . .\\b -Recurse",
    ])
    def test_hks_fix_powershell_folder_change_then_search_asks(self, ws, command):
        _asks_everywhere(ws, command, "powershell")

    def test_hks_fix_a_relative_root_after_cd_is_unplaceable(self, ws):
        assert _verdict(ws, "cd ~ && rg x") == ("card", "")
        assert _verdict(ws, "Set-Location ~; gci -Recurse | gc", "powershell") == ("card", "")

    def test_hks_fix_an_absolute_root_after_cd_is_still_judged(self, ws):
        # a placeable root keeps its own verdict: the key folder is still a BLOCK
        assert _verdict(ws, "cd /tmp && rg x ~/.ssh")[0] == "block"
        _blocks_everywhere(ws, "cd /tmp && rg x ~/.ssh")

    def test_hks_fix_gci_recurse_with_no_path_reads_the_current_folder(self, ws):
        reads = resolve_effects("powershell", {"command": "gci -Recurse | gc"},
                                str(ws)).recursive_reads
        assert [Path(r.path) for r in reads] == [Path(ws)]
        assert _verdict(ws, "gci -Recurse | gc", "powershell") is None


class TestHksFixNetworkPaths:
    """Spec 2: a network-path root cannot be placed against the home folder ->
    fail closed (card)."""

    @pytest.mark.parametrize("command", [
        "grep -r x //localhost/c$/Users/hks-user", "grep -r x '//localhost/c$/Users/hks-user'",
        "rg x '//127.0.0.1/c$/Users'", "grep -r x //", "rg x '//'",
        r"grep -r x '\\localhost\c$\Users'",
    ])
    def test_hks_fix_bash_network_root_asks(self, ws, command):
        assert _verdict(ws, command) is not None, command
        _asks_everywhere(ws, command)

    @pytest.mark.parametrize("command", [
        r"gci \\localhost\c$\Users\hks-user -Recurse | gc", "rg x //127.0.0.1/c$/Users",
        r"Copy-Item \\localhost\c$\Users .\b -Recurse",
    ])
    def test_hks_fix_powershell_network_root_asks(self, ws, command):
        _asks_everywhere(ws, command, "powershell")


class TestHksFixBracketedListings:
    """CQ 2: a recursive listing handed to a reader as an argument (`( )`,
    `$( )`, `@( )`) reads every file it lists."""

    @pytest.mark.parametrize("command", [
        "gc (gci ~ -r -file)", "sls x -Path (gci ~ -r)", "gc $(gci ~ -Recurse -File)",
        "Get-Content @(Get-ChildItem ~ -Recurse)", "gc (gci (gci ~ -r) -r)",
    ])
    def test_hks_fix_bracketed_home_listing_asks(self, ws, command):
        _asks_everywhere(ws, command, "powershell")

    def test_hks_fix_bracketed_key_folder_listing_blocks(self, ws):
        _blocks_everywhere(ws, "gc (gci ~/.ssh -r -file)", "powershell")

    def test_hks_fix_bracketed_workspace_listing_stays_free(self, ws):
        assert _verdict(ws, "gc (gci src -r -file)", "powershell") is None


class TestHksFixCardText:
    """CQ 3 (the zone card keeps the card it replaces) and CQ 4 (plain paths)."""

    def test_hks_fix_the_zone_card_keeps_the_earlier_reason(self, ws, monkeypatch):
        command = "cp -r ~ /tmp/backup-x"
        gated, _final = _chain(ws, command, "auto")
        with monkeypatch.context() as m:
            m.setattr(recursive_reads, "zone_verdict", lambda *a, **k: None)
            earlier, _f = _chain(ws, command, "auto")
        assert earlier.tier is PermissionTier.ASK_USER and earlier.reason
        assert gated.never_auto and "reads every file under" in gated.reason
        assert earlier.reason in gated.reason, (earlier.reason, gated.reason)

    @win_only
    def test_hks_fix_the_card_shows_a_plain_windows_path(self, ws):
        gated, _final = _chain(ws, "grep -r x ~", "auto")
        assert HOME in gated.reason, gated.reason
        assert "\\\\" not in gated.reason and repr(HOME) not in gated.reason


class TestHksFixIncludeGlobs:
    """CQ 5: a later include re-reads what the excludes skipped (grep: last match
    wins; rg: later globs override), so ANY include means not provably skipping."""

    @pytest.mark.parametrize("include", ["--include='*.pem'", "--include=x.txt"])
    def test_hks_fix_grep_include_after_excludes_cards(self, ws, include):
        command = _grep_excluding().replace(" x ~", f" {include} x ~")
        assert _verdict(ws, command) is not None, command
        _asks_everywhere(ws, command)

    @pytest.mark.parametrize("include", ["-g '*.pem'", "--glob='*.txt'", "--iglob '*.PEM'",
                                         "-g'*.pem'"])
    def test_hks_fix_rg_include_glob_cards(self, ws, include):
        assert _verdict(ws, _rg_excluding(extra=include)) is not None
        command = _rg_excluding().replace(" x ~", f" {include} x ~")
        assert _verdict(ws, command) is not None, command

    def test_hks_fix_excludes_alone_still_lift_the_card(self, ws):
        assert _verdict(ws, _grep_excluding()) is None
        assert _verdict(ws, _rg_excluding()) is None


class TestHksFixFindPrune:
    """CQ 6: `-prune` skips a name only when the next word ends that branch
    (`-o`, `-or`, `)`); `-name X -prune -exec cat` reads X."""

    def test_hks_fix_a_prune_anded_into_an_exec_does_not_count(self, ws):
        base = _find_pruning("\x00any.pem").replace(" -o -type f -exec cat {} +", "")
        command = base + " -o -name '*.pem' -prune -exec cat {} +"
        assert _verdict(ws, command) is not None, command

    def test_hks_fix_prunes_with_no_explicit_action_do_not_count(self, ws):
        # no explicit action: find prints the pruned name itself, xargs reads it
        d, f = _zone_globs()
        prunes = " -o ".join(f"-name '{g}' -prune" for g in d + f)
        assert _verdict(ws, f"find ~ {prunes} -o -type f | xargs cat") is not None
        assert _verdict(ws, f"find ~ {prunes} | xargs cat") is not None

    def test_hks_fix_bracketed_and_or_prunes_still_count(self, ws):
        d, f = _zone_globs()
        prunes = " -o ".join(f"-name '{g}' -prune" for g in d + f)
        assert _verdict(ws, f"find ~ \\( {prunes} \\) -o -type f -exec cat {{}} +") is None
        assert _verdict(ws, _find_pruning().replace(" -o ", " -or ")) is None


class TestHksFixFailClosedAndEveryday:
    """CQ 7a/7b, spec 5: a PowerShell lexer failure cards; everyday PowerShell
    searches run the full chain in every mode and stay free."""

    def test_hks_fix_a_lexer_failure_fails_closed(self, ws, monkeypatch):
        def boom(*_a, **_k):
            raise RuntimeError("lexer")
        monkeypatch.setattr("server.engine_rebuild.powershell_danger._lex", boom)
        reads = recursive_reads.ps_recursive_reads([], "gci -r src | gc", str(ws), [])
        assert any(r.path == "" for r in reads), reads

    def test_hks_fix_the_parsers_docstring_is_honest(self):
        from server.engine_rebuild.confinement import recursive_read_parsers as rp
        assert "Pure: words in, words out." not in (rp.__doc__ or "")

    @pytest.mark.parametrize("command", [
        "grep -r TODO .", "rg foo src/", "gci -Recurse -Filter *.py",
        "Get-ChildItem -Recurse src | Select-String TODO", "gci -r . | gc",
    ])
    def test_hks_fix_powershell_everyday_searches_stay_free_in_every_mode(
            self, ws, command, monkeypatch):
        # Every mode meets exactly the decision it met before this rule existed:
        # free wherever PowerShell runs free (the chat-only modes ask before
        # EVERY PowerShell command, their own pre-existing policy -- not this card).
        assert _verdict(ws, command, "powershell") is None
        for mode in MODES:
            gated, final = _chain(ws, command, mode, "powershell")
            with monkeypatch.context() as m:
                m.setattr(recursive_reads, "zone_verdict", lambda *a, **k: None)
                _g0, before = _chain(ws, command, mode, "powershell")
            assert (final.tier, final.reason) == (before.tier, before.reason), (mode, command)
            assert "reads every file under" not in gated.reason, (mode, command)
            if mode in ("auto", "bypass"):
                assert final.tier is PermissionTier.SAFE_AUTO, (mode, command, final.reason)

    @pytest.mark.parametrize("command", ["grep -r TODO .", "rg foo src/",
                                         "find . -name '*.py'"])
    def test_hks_fix_bash_everyday_searches_still_free_in_every_mode(self, ws, command):
        assert _verdict(ws, command) is None
        for mode in MODES:
            _gated, final = _chain(ws, command, mode)
            assert final.tier is PermissionTier.SAFE_AUTO, (mode, command, final.reason)


class TestHksFixHuntedCases:
    """Cases found by hunting past the review: the same holes in sibling forms."""

    def test_hks_fix_prunes_anded_to_an_action_through_brackets_do_not_count(self, ws):
        d, f = _zone_globs()
        prunes = " -o ".join(f"-name '{g}' -prune" for g in d + f)
        for command in (
                f"find ~ \\( {prunes} \\) -exec cat {{}} +",          # group AND action
                f"find ~ -type d \\( {prunes} \\) -o -type f -exec cat {{}} +",
                f"find ~ \\( {prunes} -o -type f \\) -exec cat {{}} +",
                f"find ~ -type f -exec cat {{}} + -o {prunes} -o -print",  # action first
                f"find ~ ! {prunes} -o -type f -exec cat {{}} +"):
            assert _verdict(ws, command) is not None, command

    @pytest.mark.parametrize("extra", ["--include='*.pem'", "--filter='+ *.pem'", "-f'+ *.pem'",
                                       "-F", "--include-from=list.txt"])
    def test_hks_fix_rsync_include_or_filter_undoes_the_excludes(self, ws, extra):
        d, f = _zone_globs()
        excludes = " ".join(f"--exclude='{g}'" for g in d + f)
        assert _verdict(ws, f"rsync -a {excludes} ~ ./b") is None
        assert _verdict(ws, f"rsync -a {extra} {excludes} ~ ./b") is not None

    @pytest.mark.parametrize("extra", ["--anchored", "--no-wildcards"])
    def test_hks_fix_tar_options_that_change_exclude_matching_card(self, ws, extra):
        d, f = _zone_globs()
        excludes = " ".join(f"--exclude='{g}'" for g in d + f)
        assert _verdict(ws, f"tar czf o.tgz {excludes} ~") is None
        assert _verdict(ws, f"tar czf o.tgz {extra} {excludes} ~") is not None

    def test_hks_fix_a_bracketed_value_as_a_listing_root_cards(self, ws):
        # `gci (Resolve-Path ~) -r | gc`: the root is computed when it runs
        assert _verdict(ws, "gci (Resolve-Path ~) -r | gc", "powershell") == ("card", "")
        _asks_everywhere(ws, "gci (Resolve-Path ~) -r | gc", "powershell")

    def test_hks_fix_a_device_path_root_cards(self, ws):
        assert _verdict(ws, "rg x '//?/C:/Users'") is not None
        assert _verdict(ws, r"gci \\?\C:\Users -r | gc", "powershell") is not None

    def test_hks_fix_a_home_or_absolute_root_needs_no_cd_rule(self, ws):
        # no folder change: the round-1 placement stands
        assert _verdict(ws, "rg x .") is None
        assert _verdict(ws, "rg x ~")[0] == "card"

    def test_hks_fix_quoted_tilde_after_cd_is_a_relative_folder(self, ws):
        assert _verdict(ws, "cd ~ && rg x '~'") == ("card", "")
