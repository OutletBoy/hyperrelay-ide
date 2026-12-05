"""Unit tests for the confinement secret-path classifier (pure, no engine)."""
from pathlib import Path

import pytest

from server.engine_rebuild.confinement.secret_paths import is_secret_path


# Every path is expressed absolute + POSIX for determinism; the classifier
# canonicalises internally, so the test does not depend on the host OS layout.
SECRET_CASES = [
    "/home/alex/project/.env",
    "/home/alex/project/.env.local",
    "/home/alex/project/.env.production",
    "/home/alex/.ssh/id_rsa",
    "/home/alex/.ssh/id_ed25519",
    "/home/alex/.aws/credentials",
    "/home/alex/.gnupg/secring.gpg",
    "/home/alex/project/server.key",
    "/home/alex/project/private.pem",
    "/home/alex/project/vault.kdbx",
    "/home/alex/.config/google-chrome/Default/Login Data",
    "/home/alex/.netrc",
    "/home/alex/.git-credentials",
]

NON_SECRET_CASES = [
    "/home/alex/project/main.py",
    "/home/alex/project/README.md",
    "/home/alex/project/src/config.py",       # 'config' in name, but not a secret file
    "/home/alex/project/environment.md",       # contains 'env' substring — must NOT match
    "/home/alex/project/keyboard_handler.py",  # contains 'key' substring — must NOT match
    "/home/alex/project/.github/workflows/ci.yml",
    "/home/alex/project/tests/test_env.py",
]


@pytest.mark.parametrize("p", SECRET_CASES)
def test_secret_paths_are_flagged(p):
    assert is_secret_path(Path(p)) is True, f"expected secret: {p}"


@pytest.mark.parametrize("p", NON_SECRET_CASES)
def test_ordinary_paths_are_not_flagged(p):
    assert is_secret_path(Path(p)) is False, f"false positive: {p}"


def test_env_directory_component_flags_children():
    # A file UNDER a .ssh / .aws / .gnupg directory is secret even with an
    # innocuous filename (the directory itself is the secret zone).
    assert is_secret_path(Path("/home/alex/.ssh/config")) is True
    assert is_secret_path(Path("/home/alex/.aws/config")) is True


def test_case_insensitive_on_windows_style_names():
    assert is_secret_path(Path("/home/alex/project/.ENV")) is True
    assert is_secret_path(Path("/home/alex/project/Server.KEY")) is True


# --- CQ P1 findings 1+2: branch-isolated case-insensitivity tripwires --------

def test_extension_branch_alone_is_case_insensitive():
    # "vault.KDBX" is NOT in _SECRET_FILENAMES, so only the extension branch
    # can flag it -- a mutant reintroducing case-sensitivity on the extension
    # compare (or a future mixed-case literal like ".PFX") fails HERE.
    assert is_secret_path(Path("/home/alex/project/vault.KDBX")) is True
    assert is_secret_path(Path("/home/alex/project/backup.Pfx")) is True


def test_directory_zone_alone_is_case_insensitive():
    # Uppercase directory component with an innocuous filename: only the
    # directory-zone branch can flag it.
    assert is_secret_path(Path("/home/alex/.SSH/config")) is True
    assert is_secret_path(Path("/home/alex/.AWS/config")) is True


# --- homekeysearch (game plan 2 job 10): a folder that HOLDS the key zones ----
# `contains_secret_zone(root, home)` is the recursive-read twin of is_secret_path:
# true when a search rooted at *root* walks into the home folder's key folders.
# Pure string logic; every spelling below is the canonical form `effects._canon`
# hands the gate (drive forms already translated, `~` already expanded).

import os as _hks_os

from server.engine_rebuild.confinement.secret_paths import (  # noqa: E402
    contains_secret_zone,
    secret_zone_names,
)

_HKS_WIN = _hks_os.name == "nt"
_HKS_HOME = r"C:\Users\hks-user" if _HKS_WIN else "/home/hks-user"


@pytest.mark.parametrize("root", [
    _HKS_HOME, _HKS_HOME + ("\\" if _HKS_WIN else "/"),
    str(Path(_HKS_HOME).parent),                      # C:\Users  | /home
    str(Path(_HKS_HOME).anchor),                      # C:\       | /
    str(Path(_HKS_HOME) / ".ssh" / ".."),             # resolves back to home
    str(Path(_HKS_HOME) / ".."),                      # the home folder's parent spelling
    str(Path(_HKS_HOME).parent / "other-user"),       # a sibling profile holds keys too
])
def test_hks_a_root_holding_the_home_folder_contains_the_key_zones(root):
    assert contains_secret_zone(root, _HKS_HOME) is True, root


@pytest.mark.skipif(not _HKS_WIN, reason="drive-letter spellings are Windows forms")
@pytest.mark.parametrize("root", [
    r"c:\users\HKS-USER", "C:/Users/hks-user", "c:/", "C:\\", "C:/Users",
    # Rooted, driveless: a POSIX shell's mount table decides where they point,
    # so the conventional home bases fail closed (/ /home /Users /root).
    "/", "/home", "/Users", "/home/someone", "/Users/someone", "/root", "/tmp/..",
])
def test_hks_windows_and_shell_spellings_contain_the_key_zones(root):
    assert contains_secret_zone(root, _HKS_HOME) is True, root


@pytest.mark.parametrize("sub", ["proj", "proj/src", "Documents/notes.txt", ".ssh"])
def test_hks_a_folder_inside_home_does_not_contain_the_home_zones(sub):
    # Inside home is not CONTAINING home: a project folder is everyday work
    # (and `.ssh` itself is is_secret_path's block, not this card).
    assert contains_secret_zone(str(Path(_HKS_HOME) / sub), _HKS_HOME) is False


@pytest.mark.skipif(not _HKS_WIN, reason="drive-letter spellings are Windows forms")
@pytest.mark.parametrize("root", ["D:\\", "D:/work", r"C:\work\repo", "/usr", "/tmp",
                                  "/home/u/proj/src", "/rootfs"])
def test_hks_unrelated_roots_do_not_contain_the_home_zones(root):
    assert contains_secret_zone(root, _HKS_HOME) is False, root


def test_hks_a_shallow_home_has_no_sibling_rule():
    # Home directly under a drive root: every top-level folder would be a
    # "sibling", so the sibling rule is off -- `C:\work` stays free.
    home = r"C:\hks" if _HKS_WIN else "/hks"
    other = r"C:\work" if _HKS_WIN else "/work"
    assert contains_secret_zone(other, home) is False
    assert contains_secret_zone(str(Path(home).anchor), home) is True


def test_hks_unplaceable_input_fails_closed():
    assert contains_secret_zone("", _HKS_HOME) is True
    assert contains_secret_zone("C:\\x\x00y", _HKS_HOME) in (True, False)  # never raises


def test_hks_zone_names_come_from_the_one_denylist():
    dirs, files = secret_zone_names()
    assert {".ssh", ".gnupg", ".aws", ".azure", ".gcloud", ".vault"} <= set(dirs)
    # every name the file side lists is itself a secret by the classifier
    for name in files:
        assert is_secret_path(Path("/h") / name), name


# ---------------------------------------------------------------------------
# searchfloor S4 -- the cloud / API key families, both ways
# ---------------------------------------------------------------------------

NEW_FAMILY_SECRETS = [
    "credentials.json", "Credentials.JSON", "secrets.json", "secrets.yaml", "secrets.yml",
    "token.json", "api-keys.txt", "api_keys.txt", "service-account.json",
    "service-account-prod.json", "service_account.json", "Service_Account-ci.JSON",
]
NEW_FAMILY_NEAR_MISSES = [
    "credentials.py", "tokens.json", "secrets_test.go", "api-keys.md", "token.json.md",
    "my-service-account.json", "service-account.yaml", "serviceaccount.json",
    "credentials.json.example",
]


@pytest.mark.parametrize("name", NEW_FAMILY_SECRETS)
def test_new_secret_families_both_ways_secret(name):
    assert is_secret_path(Path("/home/alex/project") / name) is True, name


@pytest.mark.parametrize("name", NEW_FAMILY_NEAR_MISSES)
def test_new_secret_families_both_ways_near_miss(name):
    assert is_secret_path(Path("/home/alex/project") / name) is False, name


@pytest.mark.parametrize("name", [".env.", ".env ", ".env. .", "id_rsa.", "x.pem ",
                                  "credentials.json."])
def test_trailing_dots_and_spaces_fold_to_the_secret_name(name):
    assert is_secret_path(Path("/p") / name) is True, name


@pytest.mark.parametrize("name", ["environment.", "notes.txt ", "...", "."])
def test_trailing_fold_keeps_ordinary_names_ordinary(name):
    assert is_secret_path(Path("/p") / name) is False, name


def test_every_name_pattern_family_has_a_zone_probe():
    """secret_zone_names lists one probe per pattern family (ADR-072 enforcer):
    a new pattern without a probe would let a shell exclude list that skips
    every OTHER secret name lift the card."""
    from server.engine_rebuild.confinement import secret_paths as sp
    _dirs, files = secret_zone_names()
    for pattern in sp._SECRET_FILENAME_PATTERNS:
        assert any(pattern.match(f) for f in files), pattern.pattern
