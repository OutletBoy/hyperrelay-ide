"""Secret-path denylist — the one true denylist of the confinement floor (spec §6.4).

Hard-denies READ and WRITE of credential paths in EVERY mode. This is a denylist
by deliberate exception: the target set (dotenv files, SSH/cloud/gpg key dirs,
private-key/keystore extensions, credential stores, browser login stores) is
small, stable, and enumerable — unlike shell-command expressions, where a
denylist is the wrong shape. Everything else stays read-liberal.

SCOPE (honest, per ADR-056 posture): this classifier is consulted by
PermissionEngine._validate_path, which only the FILE tools reach. Secret reads
via a SHELL tool (bash cat .env) do not pass through _validate_path and are NOT
closed here — they close at T1 when the confinement chokepoint's resolve_effects
runs this same classifier over resolved shell effects. See the T0 plan's scope
boundary section. The search tools (grep, glob) take it per file they touch,
through server/engine_rebuild/tools/search_walk.py (searchfloor).

A name is judged without its trailing dots and spaces (``.env.``, ``.env ``):
Windows opens ``.env`` for both, and on POSIX they are the same key file kept
under a near spelling.

Pattern vocabulary adapted from server/engine/telegram_security.py (100% original
HyperRelay code per CLAUDE.md §16.1 — no IP gate).

Pure + side-effect-free: no I/O, no globals mutated, deterministic. Operates on an
already-resolved pathlib.Path (the engine canonicalises before calling).
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Iterable

# ── Exact filenames (case-insensitive) that are always secret ──
_SECRET_FILENAMES: frozenset[str] = frozenset({
    # dotenv family
    ".env", ".env.local", ".env.development", ".env.production",
    ".env.staging", ".env.test",
    # SSH private/public keys + known trust files
    "id_rsa", "id_rsa.pub", "id_ed25519", "id_ed25519.pub",
    "id_ecdsa", "id_ecdsa.pub", "id_dsa", "id_dsa.pub",
    "authorized_keys", "known_hosts",
    # (bare filename "credentials" deliberately OMITTED — Helper plan-review issue 1:
    #  redundant with the .aws DIRECTORY rule, and over-broad on any file named
    #  "credentials" anywhere with no removal UI shipped in T0. .npmrc/.pypirc are
    #  KEPT deliberately: often token-bearing, over-block is safe-side.)
    # certs / private keys (bare names; extension rule also covers these)
    "server.key", "server.pem", "private.key", "private.pem",
    "ca.key", "ca.pem", "client.key", "client.pem",
    # credential stores
    ".netrc", ".npmrc", ".pypirc", ".pgpass",
    ".git-credentials", ".gitcredentials",
    "passwords.txt", "credentials.txt", "secrets.txt",
    # cloud / API key files (searchfloor S4); near misses stay allowed:
    # credentials.py, tokens.json, secrets_test.go, api-keys.md
    "credentials.json", "secrets.json", "secrets.yaml", "secrets.yml",
    "token.json", "api-keys.txt", "api_keys.txt",
    # browser login stores (Chromium / Firefox)
    "Login Data", "logins.json", "key4.db", "key3.db",
})

# ── Extensions (case-insensitive, leading dot) that are always secret ──
_SECRET_EXTENSIONS: frozenset[str] = frozenset({
    ".pem", ".key", ".p12", ".pfx", ".jks", ".keystore", ".truststore",
    ".kdbx", ".kdb",  # KeePass
})

# ── Directory names: any path component equal to one of these marks the path
#    (and everything under it) as a secret zone ──
_SECRET_DIRECTORIES: frozenset[str] = frozenset({
    ".ssh", ".gnupg", ".aws", ".azure", ".gcloud", ".vault",
})

# ── Filename regexes (matched against the FILENAME only, case-insensitive) ──
_SECRET_FILENAME_PATTERNS: tuple[re.Pattern, ...] = (
    re.compile(r"^\.env(\..+)?$", re.IGNORECASE),   # .env and .env.<anything>
    re.compile(r"^\.htpasswd$", re.IGNORECASE),
    # cloud service-account key files (searchfloor S4): service-account*.json,
    # service_account*.json
    re.compile(r"^service[-_]account.*\.json$", re.IGNORECASE),
)

#: One probe name per _SECRET_FILENAME_PATTERNS family, for secret_zone_names.
_PATTERN_PROBES = (".env.{p}", ".htpasswd", "service-account{p}.json",
                   "service_account{p}.json")


class SecretPathClassifier:
    """Reusable secret-path classifier. Stateless; safe to share/singleton."""

    def __init__(
        self,
        *,
        extra_filenames: Iterable[str] = (),
        extra_directories: Iterable[str] = (),
    ) -> None:
        # Extension point (spec §6.4): callers may widen, never narrow at runtime.
        # Normalise ALL filenames/dirs to lowercase so the case-insensitive match
        # in is_secret() holds regardless of how a literal is cased in the source
        # constants (e.g. "Login Data") — the comparison side is always lowered.
        self._filenames = {f.lower() for f in _SECRET_FILENAMES} | {
            f.lower() for f in extra_filenames
        }
        self._directories = {d.lower() for d in _SECRET_DIRECTORIES} | {
            d.lower() for d in extra_directories
        }
        # CQ P1 finding 1: the extension set gets the SAME construction-time
        # normalization as the filename/dir sets — a future mixed-case literal
        # (e.g. ".PFX") must not silently fail to match (the exact bug class
        # the "Login Data" fix targeted, on a sibling branch).
        self._extensions = {e.lower() for e in _SECRET_EXTENSIONS}

    def in_secret_directory(self, path: Path) -> bool:
        """True when a component of *path* (the last one included) is a key
        FOLDER (``.ssh``, ``.aws``, ...): a zone whose every file is blocked.
        A folder that is only NAMED like a credential file (``.env.d``) is not
        one -- its files are judged by their own names."""
        return any(p.lower() in self._directories for p in path.parts)

    def is_secret(self, resolved_path: Path) -> bool:
        # Compare on the resolved path's parts; the engine has already resolved
        # symlinks/junctions before calling, so a link into a secret zone is caught.
        if not resolved_path.parts:
            return False

        # Directory-zone rule: any component is a secret directory -- the LAST
        # one too, so the key folder itself (`grep -r x ~/.ssh`) is secret, not
        # only the files inside it (pathfloors item 9, Astra finding 10).
        if self.in_secret_directory(resolved_path):
            return True

        # `.env.` / `.env ` are judged as `.env` (module docstring).
        filename = resolved_path.name.rstrip(". ") or resolved_path.name
        filename_lower = filename.lower()

        if filename_lower in self._filenames:
            return True

        ext = Path(filename).suffix.lower()
        if ext in self._extensions:
            return True

        for pattern in _SECRET_FILENAME_PATTERNS:
            if pattern.match(filename):
                return True

        return False


# Module-level singleton for the common case.
_DEFAULT = SecretPathClassifier()


def is_secret_path(resolved_path: Path) -> bool:
    """True if the resolved path is a credential/secret path (hard-deny target)."""
    return _DEFAULT.is_secret(resolved_path)


def in_secret_directory(path: Path) -> bool:
    """True if *path* is a key folder or lies inside one (the directory-zone
    half of ``is_secret_path``, one derivation)."""
    return _DEFAULT.in_secret_directory(path)


# ── homekeysearch (game plan 2 job 10): a folder that HOLDS the key zones ──
#
# is_secret_path answers "is this path IN a secret zone". A recursive read asks
# the other question -- "does a walk from this folder REACH one" -- and the
# folders that hold the key folders are the home folder and everything above it.

#: A probe stands for a whole family of names (`*.pem`, `.env.<anything>`): no
#: real file name contains NUL, so only a wildcard glob can match a probe.
PROBE = "\x00any"

#: Rooted, driveless POSIX spellings whose first part is a conventional home
#: base: FHS `/home/<user>` and `/root`, macOS `/Users/<user>`. Closed by those
#: two standards; on Windows a POSIX shell's mount table decides where they
#: point, so they fail closed (an ancestor of a home on every system they name).
_POSIX_HOME_BASES = frozenset({"home", "users"})


def secret_zone_names() -> tuple[frozenset[str], frozenset[str]]:
    """``(folder names, file names)`` a walk must skip to stay out of every
    secret zone, derived from THIS module's denylist (no second list). File
    names include one ``PROBE`` name per extension and per pattern family."""
    files = set(_SECRET_FILENAMES)
    files |= {PROBE + ext for ext in _SECRET_EXTENSIONS}
    files |= {p.format(p=PROBE) for p in _PATTERN_PROBES}  # the pattern families
    return frozenset(_SECRET_DIRECTORIES), frozenset(files)


def _norm_parts(path: str) -> list[str]:
    import os
    import posixpath

    if path.startswith("/") and not path.startswith("//"):
        return ["/"] + [p for p in posixpath.normpath(path).split("/") if p]
    return [os.path.normcase(p) for p in Path(os.path.normpath(path)).parts]


def contains_secret_zone(root: str, home: str) -> bool:
    """True when a recursive walk from *root* reaches the home folder's key
    zones: *root* is the home folder, an ancestor of it (``C:\\``, ``/``,
    ``C:\\Users``), a sibling profile (``C:\\Users\\other`` -- only when home
    sits two or more levels below its drive root), or a POSIX home base
    (``/``, ``/home[/<u>]``, ``/Users[/<u>]``, ``/root``). Pure string logic on
    already-canonical paths. Fails CLOSED: an empty or unreadable root is True,
    and so is a network or device path (two leading slashes of either kind --
    ``\\\\localhost\\c$\\Users`` is this computer's own Users folder)."""
    try:
        if not root or root[:2].replace("\\", "/") == "//":
            return True
        if root.startswith("/") and not root.startswith("//"):
            comps = _norm_parts(root)[1:]
            if not comps or comps == ["root"]:
                return True
            if comps[0].lower() in _POSIX_HOME_BASES and len(comps) <= 2:
                return True
        rp, hp = _norm_parts(root), _norm_parts(home)
        if not rp:
            return True
        if hp[:len(rp)] == rp:
            return True                       # home itself, or a folder above it
        return len(hp) >= 3 and len(rp) == len(hp) and rp[:-1] == hp[:-1]
    except Exception:
        return True
