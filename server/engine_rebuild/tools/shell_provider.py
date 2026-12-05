"""ShellProvider -- cross-platform bash executable resolution.

This module owns the single responsibility of locating a bash interpreter
suitable for the current operating system and producing an argv list that
can be handed directly to ``subprocess.run`` with ``shell=False``.

Rationale:
    Invoking ``subprocess.run(command, shell=True)`` on Windows routes the
    command through ``cmd.exe``, which cannot execute POSIX bash syntax.
    HyperRelay's Rebuild engine must run identical bash commands across
    POSIX and Windows dev environments (the active dev host is Windows 11
    with Git for Windows installed), so we resolve a real bash binary
    up-front and spawn it explicitly with ``shell=False``.

Resolution priority (highest first):
    1. ``HYPERRELAY_BASH_PATH`` environment variable (explicit operator
       override; the path must exist on disk).  If set but pointing to a
       missing file, a warning is emitted and automatic detection continues.
    2. On Windows: canonical Git-Bash install paths, then ``shutil.which``.
    3. On Windows: WSL (``wsl.exe``) as a last-resort fallback.
    4. On POSIX: ``shutil.which('bash')``, then ``/bin/bash``.

A ``RuntimeError`` is raised if no executable can be located.
"""
from __future__ import annotations

import logging
import os
import shutil
import sys
import uuid
from pathlib import Path
from typing import Optional

_log = logging.getLogger(__name__)

__all__ = [
    "ShellProvider",
    "get_bash_argv",
    "get_bash_path",
    "get_stoppable_bash_argv",
]


_ENV_OVERRIDE_KEY = "HYPERRELAY_BASH_PATH"


def _candidate_git_bash_paths() -> list[str]:
    """Return Windows Git-Bash candidate paths, ordered by likelihood.

    The user-profile path is computed from the current username so it
    resolves for any developer machine, not just the author's. We read
    the home directory via ``Path.home()`` rather than interpolating
    ``$USERNAME`` to remain agnostic to environment-variable quirks
    (e.g., domain-joined accounts with non-standard profile layouts).
    """
    candidates: list[str] = [
        r"C:\Program Files\Git\bin\bash.exe",
        r"C:\Program Files (x86)\Git\bin\bash.exe",
    ]
    try:
        user_home = Path.home()
    except RuntimeError:
        user_home = None
    if user_home is not None:
        candidates.append(
            str(user_home / "AppData" / "Local" / "Programs" / "Git" / "bin" / "bash.exe")
        )
    return candidates


class ShellProvider:
    """Resolves a bash executable path and builds an argv list for subprocess.

    Instances are cheap; the default module-level singleton is sufficient
    for most callers. A fresh instance can be constructed in tests or when
    a caller needs to probe resolution under a modified environment.
    """

    def get_bash_path(self) -> str:
        """Return the absolute path of a bash executable for this platform.

        Raises:
            RuntimeError: no bash executable could be located under any
                of the supported resolution strategies.
        """
        override = os.environ.get(_ENV_OVERRIDE_KEY)
        if override:
            if Path(override).is_file():
                return override
            _log.warning(
                "HYPERRELAY_BASH_PATH=%r does not point to an existing file; "
                "falling back to automatic bash detection.",
                override,
            )

        if sys.platform == "win32":
            for candidate in _candidate_git_bash_paths():
                if Path(candidate).is_file():
                    return candidate
            which_bash = shutil.which("bash")
            if which_bash and which_bash.lower().endswith("bash.exe"):
                return which_bash
            # bash on PATH that is NOT bash.exe (e.g., a POSIX symlink
            # inside WSL $PATH shimmed into cmd) is unsafe to call
            # directly -- skip to the WSL fallback.
            wsl = shutil.which("wsl.exe") or shutil.which("wsl")
            if wsl:
                return wsl
        else:
            which_bash = shutil.which("bash")
            if which_bash:
                return which_bash
            if Path("/bin/bash").is_file():
                return "/bin/bash"

        raise RuntimeError(
            "No bash executable found. Install Git for Windows or ensure bash is on PATH."
        )

    def build_argv(self, command: str) -> list[str]:
        """Return an argv list ready for ``subprocess.run(..., shell=False)``.

        On Windows the argv form depends on which interpreter we resolved:

        * Git-Bash (``bash.exe``) accepts ``[bash_path, '-c', command]``
          directly -- identical to POSIX invocation.
        * WSL (``wsl.exe``) requires ``[wsl_path, '-e', 'bash', '-c', command]``
          because ``wsl.exe`` itself is a launcher for the WSL VM; the
          bash interpreter lives inside the VM and is named as a positional
          argument. ``-e`` (``--exec``) runs bash directly: without it
          wsl.exe hands the joined line to the distro's default shell, which
          expands ``$x``, ``$1`` and ``$(...)`` before bash ever sees the
          command (stopall-d-fix item 2).

        On POSIX the argv form is always ``[bash_path, '-c', command]``.
        """
        bash_path = self.get_bash_path()
        if sys.platform == "win32" and self._is_wsl_launcher(bash_path):
            return [bash_path, "-e", "bash", "-c", command]
        return [bash_path, "-c", command]

    def build_stoppable_argv(self, command: str) -> tuple[list[str], Optional[list[str]]]:
        """``build_argv``, plus the argv that ends the command inside Linux
        when it runs under WSL (stopall-d), else None.

        Killing ``wsl.exe`` on Windows does not end the processes it started
        inside Linux. So under WSL the command first records its shell's pid
        in a file of its own under ``/tmp`` (removed when the shell exits), and
        the second argv -- run on Stop -- ends that shell and every process
        under it, children first, each paused before its children are listed
        so none can start another. It exits non-zero when it found nothing to
        end, so the result can say the command was not ended there."""
        bash_path = self.get_bash_path()
        if not (sys.platform == "win32" and self._is_wsl_launcher(bash_path)):
            return self.build_argv(command), None
        pidfile = f"/tmp/hyperrelay-stop-{uuid.uuid4().hex}.pid"
        tracked = f"echo $$ > {pidfile}; trap 'rm -f {pidfile}' EXIT; {command}"
        ender = (f"f={pidfile}; [ -s $f ] || exit 3; "
                 "t() { kill -STOP $1 2>/dev/null; "
                 "for c in $(ps -o pid= --ppid $1); do t $c; done; kill -KILL $1; }; "
                 "t $(cat $f) || exit 4; rm -f $f")
        return [bash_path, "-e", "bash", "-c", tracked], [bash_path, "-e", "bash", "-c", ender]

    def to_posix_path(self, path: str) -> str:
        """Translate a Windows filesystem path to a Git-Bash POSIX path.

        Git-Bash expects ``cwd`` arguments in POSIX form (``/c/foo/bar``)
        rather than Windows form (``C:\\foo\\bar``). On non-Windows hosts
        the input is returned unchanged so callers can invoke this
        unconditionally.

        The conversion handles drive-letter absolute paths. UNC paths
        (``\\\\server\\share``) are rejected with a ``ValueError`` because
        Git-Bash maps them through a separate ``//server/share`` convention
        that we do not currently exercise and would mask bugs if silently
        mistranslated.
        """
        if sys.platform != "win32":
            return path
        if path.startswith("\\\\") or path.startswith("//"):
            raise ValueError(
                f"UNC paths are not supported by ShellProvider.to_posix_path: {path!r}"
            )
        # Normalise separators so both r"C:\foo\bar" and "C:/foo/bar" parse.
        normalised = path.replace("\\", "/")
        if len(normalised) >= 2 and normalised[1] == ":":
            drive = normalised[0].lower()
            remainder = normalised[2:]
            if not remainder.startswith("/"):
                remainder = "/" + remainder
            return f"/{drive}{remainder}"
        # Relative path or already POSIX-shaped -- hand back as-is.
        return normalised

    def _is_wsl_launcher(self, bash_path: str) -> bool:
        """Heuristic: does the resolved path point at wsl.exe rather than bash?"""
        name = Path(bash_path).name.lower()
        return name in ("wsl.exe", "wsl")


_default_provider = ShellProvider()


def get_bash_argv(command: str) -> list[str]:
    """Convenience wrapper around the module-level singleton."""
    return _default_provider.build_argv(command)


def get_bash_path() -> str:
    """Convenience wrapper around the module-level singleton."""
    return _default_provider.get_bash_path()


def get_stoppable_bash_argv(command: str) -> tuple[list[str], Optional[list[str]]]:
    """Convenience wrapper around the module-level singleton (stopall-d)."""
    return _default_provider.build_stoppable_argv(command)
