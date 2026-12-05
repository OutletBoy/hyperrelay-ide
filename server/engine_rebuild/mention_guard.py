"""Which files an @-mention may never send to a model.

Plan: docs/PLANS/rebuild-engine/2026-09-23-mentionexpand-an-at-mention-reaches-the-model-as-its-file.md
(ADDENDUM 1 of the dispatch). Used by ``mention_expand``; nothing here reads a
file's contents.

Two rules, checked in this order:

* ``may_hold_secrets(path)`` -- a HARD list no setting overrides. It starts from
  the file tools' own secret list (``confinement.secret_paths``: dotenv files,
  SSH and cloud key folders, ``.pem`` / ``.key`` / ``.p12`` / ``.pfx`` and other
  key stores, credential stores) and adds what only an attachment can reach:
  anything under a ``.git`` folder, the IDE's ``relay`` folder (live API keys,
  the roster, chats), ``roster.json`` / ``config.json`` in any folder named
  ``relay``, SSH keys under another name (``id_rsa_work``), the phone key
  (``phone-key``, ``phone-key.meta``) and the folder it lives in
  (``server.phonekey.default_dir``). Both the path as written and the path
  after links are checked, so a link named ``notes.txt`` that points at
  ``.env`` is refused, and so is a link named ``.env``.
* ``load_ignore_rules(project_root)`` -- the person's own ``.hyperrelayignore``
  at the project root, in ``.gitignore`` syntax. It can only ADD refusals: a
  ``!`` line re-includes what an earlier line of the same file excluded, never
  a secret. ``.gitignore`` itself is deliberately not a refusal list: people
  mention build output on purpose.
"""
from __future__ import annotations

import os
import re
from pathlib import Path

from server.engine_rebuild.confinement.secret_paths import is_secret_path
from server.pathguard import is_within

IGNORE_FILE = ".hyperrelayignore"

#: Names refused wherever they sit, on top of the file tools' list.
_EXTRA_SECRET_NAMES = frozenset({
    "phone-key", "phone-key.meta", "credentials.json", "secrets.json",
})
#: SSH private keys saved under another name (id_rsa_work, id_ed25519.bak).
_SSH_KEY_NAME = re.compile(r"^id_(rsa|dsa|ecdsa|ed25519)", re.IGNORECASE)
#: Names refused when the folder holding them is called ``relay``.
_RELAY_SECRET_NAMES = frozenset({"roster.json", "config.json"})


def _folders_that_hold_secrets() -> list[str]:
    """The IDE's relay folder and the phone key's folder, when known."""
    found = []
    try:
        from server.routes.shared_state import state
        if getattr(state, "relay_dir", ""):
            found.append(state.relay_dir)
    except Exception:
        pass
    try:
        from server.phonekey import default_dir
        found.append(str(default_dir()))
    except Exception:
        pass
    return found


def _named_like_a_secret(path: Path) -> bool:
    if is_secret_path(path):
        return True
    parts = [p.lower() for p in path.parts]
    if ".git" in parts[:-1] or (parts and parts[-1] == ".git"):
        return True
    name = path.name.lower()
    if name in _EXTRA_SECRET_NAMES or _SSH_KEY_NAME.match(name):
        return True
    return len(parts) >= 2 and parts[-2] == "relay" and name in _RELAY_SECRET_NAMES


def may_hold_secrets(path) -> bool:
    """True when the file or folder at ``path`` must never be sent to a model.

    ``path`` may be relative to nothing in particular; it is judged both as
    written (made absolute) and with links resolved.
    """
    try:
        written = Path(os.path.abspath(os.fspath(path)))
        resolved = Path(os.path.realpath(os.fspath(path)))
    except (TypeError, ValueError, OSError):
        return True  # a path that cannot be judged is never sent
    for candidate in (written, resolved):
        if _named_like_a_secret(candidate):
            return True
    for folder in _folders_that_hold_secrets():
        if is_within(folder, resolved) or is_within(folder, written):
            return True
    return False


# ---------------------------------------------------------------------------
# .hyperrelayignore -- gitignore syntax
# ---------------------------------------------------------------------------

def _glob_to_regex(glob: str) -> str:
    """One gitignore pattern body (no leading ``/``, no trailing ``/``) as a regex."""
    out = []
    i, n = 0, len(glob)
    while i < n:
        c = glob[i]
        if c == "*":
            if glob[i:i + 3] == "**/":
                out.append("(?:.*/)?")
                i += 3
                continue
            if glob[i:i + 2] == "**" and i + 2 == n:
                out.append(".*")
                i += 2
                continue
            out.append("[^/]*")
        elif c == "?":
            out.append("[^/]")
        elif c == "[":
            end = glob.find("]", i + 1)
            if end == -1:
                out.append(re.escape(c))
            else:
                body = glob[i + 1:end]
                if body.startswith("!"):
                    body = "^" + body[1:]
                out.append("[" + body.replace("\\", "\\\\") + "]")
                i = end
        elif c == "\\" and i + 1 < n:
            i += 1
            out.append(re.escape(glob[i]))
        else:
            out.append(re.escape(c))
        i += 1
    return "".join(out)


class IgnoreRules:
    """The compiled lines of one ``.hyperrelayignore``; the last matching line wins."""

    def __init__(self, lines=()):
        flags = re.IGNORECASE if os.name == "nt" else 0
        self._rules = []
        for raw in lines:
            line = raw.rstrip("\r\n")
            if not line.strip() or line.startswith("#"):
                continue
            line = line.rstrip()
            negate = line.startswith("!")
            if negate:
                line = line[1:]
            elif line.startswith("\\!") or line.startswith("\\#"):
                line = line[1:]
            dir_only = line.endswith("/")
            line = line.rstrip("/")
            if not line:
                continue
            anchored = "/" in line
            line = line.lstrip("/")
            body = _glob_to_regex(line)
            pattern = ("^" if anchored else "^(?:.*/)?") + body + "$"
            self._rules.append((re.compile(pattern, flags), negate, dir_only))

    def __bool__(self):
        return bool(self._rules)

    def _verdict(self, path: str, is_dir: bool):
        verdict = None
        for regex, negate, dir_only in self._rules:
            if dir_only and not is_dir:
                continue
            if regex.match(path):
                verdict = not negate
        return verdict

    def matches(self, relpath: str, is_dir: bool = False) -> bool:
        """True when the project path ``relpath`` (``/``-separated) is ignored.

        As in git, nothing under an ignored folder can be re-included.
        """
        path = str(relpath).replace("\\", "/").strip("/")
        if not path or not self._rules:
            return False
        pieces = path.split("/")
        for depth in range(1, len(pieces)):
            if self._verdict("/".join(pieces[:depth]), True):
                return True
        return bool(self._verdict(path, is_dir))


def load_ignore_rules(project_root) -> IgnoreRules:
    """The project's ``.hyperrelayignore``, read now; no file means no rules."""
    if not project_root:
        return IgnoreRules()
    try:
        with open(os.path.join(project_root, IGNORE_FILE), "r",
                  encoding="utf-8-sig", errors="replace") as handle:
            return IgnoreRules(handle.readlines())
    except OSError:
        return IgnoreRules()
