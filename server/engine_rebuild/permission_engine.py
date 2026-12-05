"""
permission_engine.py -- Tool-execution permission classifier.

Every tool invocation dispatched by the Rebuild engine passes through
this module. The classifier assigns one of three tiers:

    SAFE_AUTO -- run without interaction
    ASK_USER  -- run only after explicit user approval
    BLOCK     -- refuse unconditionally

The engine exposes a single public surface (PermissionEngine) and four
immutable value types. All classification is stateless apart from an
in-session denial log consumed by the dispatcher.

Structural notes
----------------
* Bash commands are parsed into a structural AST (via bash_parser) and
  the danger-pattern table is walked before any command-name check.
  This ensures a payload like `echo "$(rm -rf /)"` is caught even
  though the outer command looks benign.
* Filesystem paths are resolved to their canonical absolute form and
  compared against the session's trusted root; anything outside that
  root, or pointing at known system locations, is BLOCK-ed.
* Yolo promotion is a separate, opt-in step applied by the executor
  after classification -- the engine itself never rewrites a decision
  implicitly.
"""

from __future__ import annotations

import dataclasses
import enum
import logging
import os
import re
from pathlib import Path
from typing import Optional, TYPE_CHECKING

if TYPE_CHECKING:
    from server.engine_rebuild.tool_base import BaseTool

from server.engine_rebuild.bash_parser import (
    BashAST,
    CommandNode,
    DangerousPattern,
    get_command_names,
    has_dangerous_pattern,
    parse_bash_command,
    collect_cmd_pairs,   # (name, args) pairs -- launcher decomposition needs the args, not just names
)
from server.engine_rebuild.shell_danger import matches_danger, ps_flag_matcher
from server.engine_rebuild.powershell_danger import (
    PS_CRADLE_SENTINEL,
    PS_DANGEROUS_PATTERNS,
    PS_OPAQUE_SENTINEL,
    ps_command_pairs,
)
from server.engine_rebuild.powershell_classifier import classify_powershell
from server.engine_rebuild.confinement.path_spelling import resolve_plain
from server.engine_rebuild.nested_interpreter import (
    NESTED_LAUNCHERS,
    DEFAULT_DEPTH_CAP as _NESTED_DEPTH_CAP,
    extract_launcher_payload,
    cmd_payload_is_dangerous,
    script_file_form,
    launcher_script_token,
    start_process_targets_launcher,
)

# AXIS-2 mode-aware approval (C2 Slice B). DIRECT submodule form -- the safe pattern
# mode_state.py itself uses; avoids any partial-package-init edge if __init__ loads
# permission_engine before the mode_policy line. No import cycle: mode_policy imports
# only enum; mode_state imports mode_policy; neither imports permission_engine.
from server.engine_rebuild.mode_policy import (
    Tier, tool_tier, call_tier, approval_posture, RELAY_TOOL_NAMES, UNGATED_CONTROL_TOOLS,
)
from server.engine_rebuild.mode_state import get_mode as get_session_mode

# Confinement floor (ADR-057): the secret-path hard-deny consulted in _validate_path,
# the reach-jail grant store (module singleton -- grants outlive the per-request
# engine), the shared containment predicate, and the interim user-pointed matcher.
from server.engine_rebuild.confinement.secret_paths import is_secret_path
from server.engine_rebuild.confinement.grant_singleton import (
    get_grant_store as _grant_store,
)
from server.engine_rebuild.confinement.reach import is_under, pointed_paths
from server.engine_rebuild.confinement.egress import pointed_hosts as _pointed_hosts
from server.engine_rebuild.confinement.protected_paths import is_protected_path
from server.engine_rebuild.confinement.security_settings import (
    live_settings as _live_settings,
)
from server.engine_rebuild.confinement.audit_hooks import record_pointed_grant

logger = logging.getLogger(__name__)

__all__ = [
    "PermissionTier",
    "PermissionDecision",
    "SessionPermConfig",
    "PermissionEngine",
    "DANGEROUS_PATTERNS",
    "external_include_approved",
]


# ---------------------------------------------------------------------------
# Tier enum & value types
# ---------------------------------------------------------------------------


class PermissionTier(enum.Enum):
    SAFE_AUTO = "safe_auto"
    ASK_USER = "ask_user"
    BLOCK = "block"


@dataclasses.dataclass(frozen=True)
class PermissionDecision:
    tier: PermissionTier
    reason: str
    resolved_path: Optional[str] = None
    never_auto: bool = False   # set by a check_permission carve-out (e.g. config self-protection)
                               # promoted outside bypass; in bypass only bypass_walls stops a call.
    card_kind: str = ""        # T1-e1 T3: the confinement CARD ORIGIN -- "reach" | "egress" | "".
                               # TWO reach origins + one egress origin (NOT a single writer, corrected
                               # T1-e1-R2): confinement/gate.py stamps the effects/shell reach card + the
                               # egress card; _validate_path in THIS module stamps the FILE-TOOL reach
                               # card, because the gate's axis-1 passthrough forwards that already-
                               # never_auto file-tool decision untouched. The tree-wide origin set is
                               # pinned by tests/test_effect_card_payload.py's AST tripwire. Tells the
                               # approval card which grant-scope buttons to render and the accept-branch
                               # whether resolved_path is a path or a host.
    notice_id: str = ""        # e2-s3: which TOGGLEABLE feature produced this decision --
                               # "out_of_workspace_write_block" | "egress_posture" |
                               # "read_confinement" | "". Deliberately separate from card_kind:
                               # card_kind answers "which grant-scope buttons", and a posture BLOCK
                               # has none, so reusing it would render an affordance for a grant that
                               # cannot be made. e2-s2's Safety Notice reads this to deep-link the
                               # exact Settings toggle (§2.3's two-case honesty: a hard-floor BLOCK
                               # leaves it EMPTY and gets no pointer, because there is nothing to
                               # switch). USER-SIDE ONLY -- the model receives the terse reason, never
                               # a feature id, which would be a "flip X to continue" script.


@dataclasses.dataclass(frozen=True)
class SessionPermConfig:
    working_dir: str
    yolo_mode: bool = False
    allowed_tool_ids: frozenset = frozenset()
    external_include_allowlist: tuple = ()
    """Tuple of absolute path strings approved for @include resolution
    outside the workspace root.  An empty tuple (the default) denies all
    external includes.  Each entry is compared against the resolved absolute
    path of the include target; a match grants approval for that single path.
    Yolo mode also grants approval regardless of this list.
    """
    user_turn_text: str = ""
    """The user's OWN message text for this turn (T1-c). Threaded from both
    SessionPermConfig construction sites so the engine can extract user-pointed
    paths (spec sec.6.2 interim matcher) and auto-grant them. Defaults to the
    empty string, which yields no pointed paths -- every existing constructor
    stays behavior-identical."""


# ---------------------------------------------------------------------------
# Danger pattern table (independently derived; see CLAUDE.md Section 4.5.3)
# ---------------------------------------------------------------------------
#
# Each entry captures a class of bash operation that is categorically
# irreversible, privilege-escalating, or capable of escaping the session
# trust envelope. A match at any level of the parsed AST (including inside
# $(...) and `...` subshells) promotes the decision to BLOCK.


DANGEROUS_PATTERNS: list[DangerousPattern] = [
    DangerousPattern(
        commands=("rm",),
        flags=("-r", "-R", "--recursive"),
        description="Recursive deletion erases directory trees with no recovery path.",
        case_sensitive=False,
    ),
    DangerousPattern(
        commands=("rm",),
        flags=("-f", "--force"),
        description="Force deletion bypasses prompts and error-on-missing guards.",
        case_sensitive=False,
    ),
    DangerousPattern(
        commands=("dd",),
        flags=(),
        description="Block-level writer can overwrite whole volumes or raw devices.",
        case_sensitive=False,
    ),
    DangerousPattern(
        commands=(
            "mkfs",
            "mkfs.ext2", "mkfs.ext3", "mkfs.ext4",
            "mkfs.xfs", "mkfs.btrfs",
            "mkfs.fat", "mkfs.vfat", "mkfs.ntfs",
        ),
        flags=(),
        description="Filesystem formatter discards every byte on the target device.",
        case_sensitive=False,
    ),
    DangerousPattern(
        commands=("fdisk", "sfdisk", "cfdisk", "parted", "gparted"),
        flags=(),
        description="Partition-table utility can render a disk unreadable.",
        case_sensitive=False,
    ),
    DangerousPattern(
        commands=("sudo", "doas", "su"),
        flags=(),
        description="Privilege escalation steps outside the session trust boundary.",
        case_sensitive=False,
    ),
    DangerousPattern(
        commands=("shutdown", "reboot", "halt", "poweroff", "init", "telinit"),
        flags=(),
        description="Host power-state transition terminates the running process.",
        case_sensitive=False,
    ),
    DangerousPattern(
        commands=("format", "diskpart"),
        flags=(),
        description="Windows volume formatter destroys existing drive contents.",
        case_sensitive=False,
    ),
    DangerousPattern(
        commands=("chown", "chgrp"),
        flags=("-R", "--recursive"),
        description="Recursive ownership change can corrupt OS-managed trees.",
        case_sensitive=False,
    ),
    DangerousPattern(
        commands=("iptables", "ip6tables", "nft", "ufw", "firewall-cmd", "netsh"),
        flags=(),
        description="Firewall edit alters host reachability and can self-lockout.",
        case_sensitive=False,
    ),
    DangerousPattern(
        commands=("userdel", "groupdel", "useradd", "groupadd", "passwd"),
        flags=(),
        description="Identity database edit reshapes authentication state host-wide.",
        case_sensitive=False,
    ),
    DangerousPattern(
        commands=("crontab",),
        flags=("-r",),
        description="Crontab removal wipes all scheduled job definitions for the user.",
        case_sensitive=False,
    ),
]


# ---------------------------------------------------------------------------
# NET-EGRESS metadata floor (shared bash + powershell -- spec sec.3.4 / sec.4.2)
# ---------------------------------------------------------------------------
#
# A yolo-proof BLOCK on cloud-instance metadata endpoints. HONEST LABEL: this is
# a SPEED-BUMP, not a true egress floor (spec sec.3.4). It is trivially evadable
# (DNS names, decimal/hex IP encodings, $(...) construction) and is inert on child
# processes the classifier never sees. The real egress boundary is an OS-level
# network sandbox (deferred). It is still worth shipping: it stops the casual /
# copy-pasted SSRF-to-metadata exfil idiom (`curl 169.254.169.254/...`) under
# force-yolo, where nothing else would. Substring scan over the raw command --
# applied identically to bash and powershell so neither shell is a bypass.

_METADATA_EGRESS_MARKERS: tuple[str, ...] = (
    "169.254.169.254",          # AWS / Azure / GCP / OpenStack link-local IMDS
    "metadata.google.internal",  # GCP metadata hostname
    "100.100.100.200",          # Alibaba Cloud metadata
)


def _has_metadata_egress(command: str) -> bool:
    """True when *command* references a known cloud-metadata egress endpoint.

    Speed-bump only (spec sec.3.4): a raw substring scan, shell-agnostic. Over-
    blocking a benign command that merely mentions the literal IP is acceptable
    (vanishingly rare; safe on a danger floor)."""
    if not command:
        return False
    low = command.lower()
    return any(marker in low for marker in _METADATA_EGRESS_MARKERS)


# ---------------------------------------------------------------------------
# repl catastrophic speed-bump (spec sec.6 -- BYPASS-override repl floor)
# ---------------------------------------------------------------------------
#
# HONEST SPEED-BUMP, not a boundary (spec sec.6). NUCLEAR-ONLY: matches only unambiguous,
# irreversible, system-level destruction -- deliberately NOT routine-destructive ops
# (single-file delete, ./subdir clean, bare subprocess), which ride bypass auto-run or the
# card in other modes (calibration bar: powershell_danger.py:100-104). A naive scan cannot
# tell os.remove('temp') from os.remove('/etc/x') -- that arg-dependent class is exactly why
# the real boundary is the deferred OS-FS slice (S14/ADR-049). NEVER assert completeness:
# Python is uninspectable (getattr/__import__/exec/encoded strings defeat any scan); this
# catches the naive/casual forms only.
_REPL_CATASTROPHIC = re.compile(
    r"rm\s+-[a-z]*r[a-z]*f?\s+['\"]?(/|~)(['\"\s]|$|\*)"      # rm -rf / | ~ | /*  (root/home, NOT a subdir)
    r"|shutil\.rmtree\(\s*['\"](/|~|[a-zA-Z]:\\)"            # rmtree of a filesystem root
    r"|\bmkfs\b|\bformat\s+[a-zA-Z]:|dd\s+[^\n]*\bof=/dev/"  # disk format / raw-device write
    r"|:\(\)\s*\{\s*:\s*\|\s*:\s*&?\s*\}\s*;\s*:",           # classic bash fork bomb
    re.IGNORECASE,
)


def _repl_payload_is_catastrophic(code: str) -> bool:
    return bool(code) and bool(_REPL_CATASTROPHIC.search(code))


# The opaque executors -- tools whose payload runs arbitrary uninspectable code
# (repl = Python; bash/powershell can spawn an interpreter). effects.py cannot see
# a file write performed inside such a payload, so they carry the T1-e1s R2 protected-
# surface speed-bump (T2) + the protected_integrity post-execution net (T1).
_OPAQUE_EXECUTORS = frozenset({"repl", "bash", "powershell"})


# Config sections the AI may never write (config_write_guard reads this tuple; one list).
# security.* / feature_flags.*: its own safety switches (ADR-058 c4; A3's settings live
# under security.a3_overseer., covered by "security." -- no separate entry). telegram.*:
# the remote chat bridge -- who may control the IDE from outside (allowed chat ids,
# enabled, remote auto-approve). mcp.* / mcp_servers.*: the add-on servers the IDE starts
# on its own (command, args, env). Settings naming where a saved key is SENT (base_url
# and its spellings) are guarded by name wherever they sit (config_write_guard
# .is_routing_key), not listed here. tools.terminal_enabled is an availability grant,
# not a brake removal: out by design (Slice-B Step 2.5). Extend when the config schema
# adds a section of these kinds; census and reasons: docs/Master-Project-Guide/rebuild/
# backend/tools/config-write-guard.md.
_PROTECTED_CONFIG_PREFIXES = (
    "security.", "feature_flags.", "telegram.", "mcp.", "mcp_servers.",
)


# ---------------------------------------------------------------------------
# Command / tool classification sets
# ---------------------------------------------------------------------------


# The bash command sets, the name normalisation and the write-redirect check live
# in bash_command_classifier (permsafe-A, sec-9 extraction); re-exported here so
# every `permission_engine._X` import keeps resolving to the same object.
from server.engine_rebuild.bash_command_classifier import (  # noqa: E402,F401
    _ASK_USER_BASH_COMMANDS,
    _PLAN_MODE_BASH_MUTATORS,
    _READ_ONLY_BASH_COMMANDS,
    _WRITE_REDIR_OPS,
    _ast_has_write_redirect,
    _normalize_command_name,
    classify_command_names,
    heredoc_shell_bodies,
)


_READ_ONLY_TOOL_IDS = frozenset({
    "glob", "grep", "file_read", "read_file", "read",
    "directory_list", "list_directory", "ls",
})


_WRITE_TOOL_IDS = frozenset({
    "file_write", "write_file", "write",
    "file_edit", "edit_file", "edit",
    "create_file", "file_delete", "delete_file",
    "move_file", "copy_file",
})


# C2 F2: PLAN mode's plan-artifact writes are restricted to this workspace-relative dir.
_PLAN_OUTPUT_SUBDIR = "plans"
# The plan-mode write gate's mode and write test, shared with the prompt (plan_write_gate.py).
from server.engine_rebuild.plan_write_gate import PLAN_MODE as _PLAN_MODE, is_plan_write as _is_plan_write  # noqa: E402
# Destructive EDIT-tier ops that must CARD even under plans/ (no auto-delete of a prior plan --
# Helper advisory A). Used only for the no-tool-instance path; a tool instance uses is_destructive().
_PLAN_MODE_DELETE_TOOL_IDS = frozenset({"file_delete", "delete_file", "move_file"})


_PATH_PARAM_KEYS = (
    "path", "file_path", "target_path", "dir_path", "filepath", "dest",
)


# Literal system-path prefixes that must never be targeted by a tool
# regardless of how the Path object happens to resolve on this host.
# Prefixes are compared against the raw input after normalizing separators
# and case, so the comparison is stable across POSIX and Windows hosts.
_LITERAL_SYSTEM_MARKERS: tuple[str, ...] = (
    "/etc/", "/usr/", "/bin/", "/sbin/", "/boot/",
    "/proc/", "/sys/", "/dev/", "/root/", "/var/log/",
    "c:/windows/", "c:/system32/", "c:/program files/", "c:/program files (x86)/",
)


_POSIX_SYSTEM_ROOTS: tuple[str, ...] = (
    "/etc", "/usr", "/bin", "/sbin", "/boot",
    "/proc", "/sys", "/dev", "/root",
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _os_name() -> str:
    """Platform id for root-list selection.

    Tests patch this so a fake Windows/POSIX check does not rewrite
    global os.name. pathlib.Path.resolve() instantiates PosixPath vs
    WindowsPath from the live os.name; swapping that on the other
    host raises UnsupportedOperation.
    """
    return os.name


def _compute_windows_system_roots() -> list[Path]:
    roots: list[Path] = []
    windir = os.environ.get("WINDIR") or os.environ.get("SystemRoot")
    if windir:
        try:
            roots.append(Path(windir).resolve())
        except OSError:
            roots.append(Path(windir))
    sysdrive = os.environ.get("SystemDrive", "C:")
    for sub in ("Windows", "Program Files", "Program Files (x86)"):
        candidate = Path(f"{sysdrive}\\{sub}")
        try:
            roots.append(candidate.resolve())
        except OSError:
            roots.append(candidate)
    return roots


def _resolve_system_roots() -> tuple[Path, ...]:
    out: list[Path] = []
    if _os_name() == "nt":
        out.extend(_compute_windows_system_roots())
    else:
        for p in _POSIX_SYSTEM_ROOTS:
            candidate = Path(p)
            try:
                out.append(candidate.resolve())
            except OSError:
                out.append(candidate)
    # Deduplicate while preserving order.
    seen: set[str] = set()
    unique: list[Path] = []
    for r in out:
        key = str(r).lower()
        if key in seen:
            continue
        seen.add(key)
        unique.append(r)
    return tuple(unique)


def _is_under(child: Path, parent: Path) -> bool:
    try:
        child.relative_to(parent)
        return True
    except ValueError:
        return False


# The action fingerprint (the Recently Blocked pass and the denial count key on it) lives in
# action_fingerprint.py; re-exported here so `permission_engine._fingerprint` keeps resolving.
from server.engine_rebuild.action_fingerprint import _fingerprint  # noqa: E402,F401


def _extract_path(params: dict, tool: Optional["BaseTool"] = None) -> Optional[str]:
    """The path string the floor will validate, or None when the call carries none.

    THE KEY SET IS A UNION -- the tool's own ``path_params()`` declaration FIRST, then
    the module vocabulary above -- and the union is load-bearing rather than belt-and-
    braces. ``BaseTool.path_params`` defaults to ``()``, so switching to the
    declaration ALONE would have stripped the floor from every file tool that has not
    yet declared, the instant this landed: exactly the silent widening the declaration
    was introduced to prevent, shipped by the fix for it. The module tuple can be
    retired later, as its own step, once the roster test proves declaration is
    universal -- not before.

    Declaration first, deliberately: the tool is the authority on which of ITS
    parameters is a path, so a stray module-vocabulary key that is not in this tool's
    schema must not outrank the key the tool named. For every tool shipping today the
    two orders agree (each declares a key the module tuple already contained), so the
    ordering choice costs no existing behaviour.

    ``tool`` is optional because one caller genuinely cannot always supply one, and
    because omitting it must stay behaviour-identical to the pre-declaration engine
    rather than silently yielding nothing.
    """
    seen: set[str] = set()
    keys: list[str] = []
    if tool is not None:
        try:
            declared = tool.path_params()
        except Exception:
            # A tool whose declaration raises must not take the floor down with it;
            # the module vocabulary still applies and the roster test is where a
            # broken declaration is meant to be caught, loudly and at author time.
            logger.warning(
                "_extract_path: path_params() raised for tool %r -- falling back to "
                "the module key vocabulary",
                getattr(tool, "name", tool),
                exc_info=True,
            )
            declared = ()
        for key in declared or ():
            if isinstance(key, str) and key and key not in seen:
                seen.add(key)
                keys.append(key)
    for key in _PATH_PARAM_KEYS:
        if key not in seen:
            seen.add(key)
            keys.append(key)

    for key in keys:
        value = params.get(key)
        if isinstance(value, str) and value:
            return value
    return None


def _matches_literal_system_marker(raw_path: str) -> Optional[str]:
    norm = raw_path.replace("\\", "/").lower().strip()
    for marker in _LITERAL_SYSTEM_MARKERS:
        if norm.startswith(marker) or norm == marker.rstrip("/"):
            return marker
    return None


def _notice(feature_id: str, session_id: str, summary: str) -> None:
    """Queue the USER-side note for a refusal this module is about to return
    (e2-s2a-R1; design sec-2.3).

    WHY THIS EXISTS, since the gate already had one. The gate reaches SHELL-
    RESOLVED effects; ``_validate_path`` is the FILE-TOOL half of the same
    protections. Before this, `bash cat .env` was refused with an explanation and
    a `file_read` of the same file with none -- measured live, one action, two
    BLOCKs, one card.

    EMIT-ONLY, AND THE WORD IS EXACT. Every call site stands immediately before a
    ``return`` whose tier, reason and resolved path this slice does not touch;
    nothing reads the result and its failure mode is silence. Proven rather than
    asserted by ``test_a_raising_emitter_leaves_the_refusal_byte_identical``.

    NO SESSION MEANS NO CHANNEL -- a real limit, not a tidy guard.
    ``_check_plan_mode_block`` calls ``_validate_path`` WITHOUT a session id, so a
    floor refusal reached through plan mode has nowhere to deliver a note and
    queues nothing, rather than parking one under the empty key where it would
    never drain. Threading the session through that call would also feed
    ``_reach_allows``, so it is a decision-path change and deliberately not made
    here; the refusal is still audited. Full reasoning in the module guide.

    THE FEATURE ID IS A CODE CONSTANT, never built from the reason string: the
    registry is the enforcer. The model-facing ``reason`` and this user-facing
    ``summary`` stay separate texts, because merging them would leak one channel
    into the other whichever way the merge went.

    The import is local, matching the gate's posture -- a new top-level import
    into the confinement package is how partial-init cycles get reopened.
    """
    if not session_id:
        return
    try:
        from server.engine_rebuild.confinement import safety_notice

        safety_notice.emit(feature_id, session_id=session_id, summary=summary)
    except Exception:
        # The audit CALL SITE's posture: a generalized catch, because a TypeError
        # from a malformed payload must not reach the code that is about to
        # return a BLOCK. ``emit`` already swallows; this is the second wall.
        pass


# ---------------------------------------------------------------------------
# External-include approval gate
# ---------------------------------------------------------------------------


def external_include_approved(
    include_path: "str | Path",
    _workspace_root: "str | Path",
    session_perm_config: "SessionPermConfig | None" = None,
) -> bool:
    """Return True when *include_path* is approved for resolution outside the workspace.

    An @include target that resolves to a path outside the workspace root
    tree is considered external.  External includes are denied by default to
    prevent instruction files from silently pulling in content from arbitrary
    locations on the host filesystem.

    Approval is granted when any of the following holds:

    * ``session_perm_config`` is not ``None`` and ``session_perm_config.yolo_mode``
      is ``True`` -- yolo sessions grant unrestricted include resolution.
    * The resolved absolute path string of *include_path* appears verbatim in
      ``session_perm_config.external_include_allowlist`` -- an explicit operator
      approval for that specific path.

    In all other cases (including when *session_perm_config* is ``None``) the
    function returns ``False`` (default-deny).

    Parameters
    ----------
    include_path:
        The candidate include target as returned by ``_resolve_include``.
        May be a ``str`` or ``Path``; resolved to an absolute canonical form
        internally.
    _workspace_root:
        The workspace root path.  Accepted for API symmetry and future sub-path
        checks (e.g., allowlist entries expressed as relative-to-workspace
        patterns); not consulted by the current implementation.
    session_perm_config:
        The session's permission configuration.  ``None`` is treated as
        default-deny (non-interactive or unconfigured sessions refuse all
        external includes).

    Returns
    -------
    bool
        ``True`` if the external include is approved; ``False`` if denied.
    """
    if session_perm_config is None:
        return False

    if session_perm_config.yolo_mode:
        return True

    try:
        resolved_str = str(Path(include_path).resolve())
    except OSError:
        return False

    return resolved_str in session_perm_config.external_include_allowlist


# ---------------------------------------------------------------------------
# Engine
# ---------------------------------------------------------------------------


class PermissionEngine:
    """Classify tool invocations against the session's trust policy."""

    def __init__(self, config: SessionPermConfig) -> None:
        self._config = config
        try:
            self._root = Path(config.working_dir).resolve()
        except OSError:
            self._root = Path(config.working_dir)
        self._system_roots = _resolve_system_roots()
        self._denials: set[str] = set()
        # Confinement reach (T1-c / spec sec.6.2): canonical user-pointed paths
        # extracted from THIS turn's own message text. pointed_paths is
        # never-raise (it drops un-canonicalizable tokens), so a bad turn text
        # simply yields no pointed paths rather than failing engine construction.
        self._pointed: frozenset[str] = pointed_paths(
            config.user_turn_text, config.working_dir
        )
        # Confinement egress (T1-e1s rider 4): canonical lowercased hostnames of
        # http(s) URLs the user named in THIS turn's own message text. Never-raise
        # (a bad turn text simply yields no pointed hosts). Feeds the gate's egress
        # step so a user-pointed host auto-allows -- "pointing IS the grant", egress
        # edition. Same genuine-user-turn source as _pointed (the taint guard).
        self._pointed_hosts: frozenset[str] = _pointed_hosts(config.user_turn_text)

    # -- Public API ---------------------------------------------------------

    @property
    def config(self) -> SessionPermConfig:
        return self._config

    @property
    def root(self) -> str:
        """Canonical workspace root string -- the reach jail's seed (T1-c gate)."""
        return str(self._root)

    @property
    def pointed(self) -> frozenset[str]:
        """Canonical user-pointed paths for this turn (T1-c gate reach input)."""
        return self._pointed

    @property
    def pointed_hosts(self) -> frozenset[str]:
        """Lowercased user-pointed egress hosts for this turn (T1-e1s gate egress input)."""
        return self._pointed_hosts

    def seed_pointed_grants(self, session_id: str) -> None:
        """Record this turn's user-pointed paths as SESSION-scope grants (T1-c).

        A path the user names in their own message is auto-granted for the
        session -- it is user-authored intent, not agent-initiated reach (spec
        sec.6.2). Recording them as grants (a) makes the do-time gate and any
        follow-up turn honor them, and (b) surfaces them in the active-grants
        indicator (T1-e). Idempotent: re-granting the same path is a no-op set
        add. Called by the live stream handler right after engine construction.
        """
        store = _grant_store()
        # Which paths were ALREADY granted before this turn's re-seed. Captured
        # BEFORE granting so the audit line fires only for NEWLY pointed paths
        # (this method re-seeds on EVERY turn -- without the dedupe the audit
        # would gain one line per pointed path per turn).
        # NOTE: deliberately NOT is_granted -- that CONSUMES a once-grant
        # (grant_store.py:129-135). live_grants is a pure read.
        try:
            already = {g.get("path") for g in store.live_grants(session_id)}
        except Exception:
            already = set()
        for p in self._pointed:
            # origin="user_pointed" (T1-e1-R2): mark the provenance so the grants
            # panel can say this grant exists because the user NAMED the path, not
            # because a scope button was clicked (the smoke's grants-listing gap).
            store.grant(p, session_id, "session", origin="user_pointed")
            if p not in already:
                record_pointed_grant(session_id, p)

    def check_permission(
        self,
        tool_name: str,
        params: dict,
        session_id: str = "",
        tool: Optional["BaseTool"] = None,
    ) -> PermissionDecision:
        tname = (tool_name or "").strip()
        # TODO: EXTRACT (sec-9) -- bypass reads this call's arguments from the dispatcher
        # (truebypass F2, bypass_walls.call_context), never from a store kept between calls.
        params = params if isinstance(params, dict) else {}

        gated = self._check_plan_mode_block(tname, session_id, params, tool=tool)
        if gated is not None:
            return gated

        # T1-e1s R2 T2 speed-bump: an OPAQUE-EXECUTOR payload (repl/bash/powershell)
        # that LITERALLY names a HyperRelay safety-state file is a never_auto card --
        # it cards even in bypass (joins the dangerous-action interim class ADR-058 dec 2
        # reserves interruption for). BEFORE the allowlist so neither an allowlist grant
        # nor bypass promotion waves it through. NAIVE forms only (an encoded/runtime-built
        # payload defeats any literal scan -- the protected_integrity net is the reversal
        # for those; NEVER asserts completeness). READS are untouched: this guards EXECUTE
        # payloads only, and a raw file_read of any relay file never reaches this branch.
        if tname in _OPAQUE_EXECUTORS:
            _payload = params.get("code") if tname == "repl" else params.get("command")
            if isinstance(_payload, str) and _payload:
                from server.engine_rebuild.confinement.protected_paths import (
                    payload_references_protected_surface,
                )
                if payload_references_protected_surface(_payload):
                    return PermissionDecision(
                        tier=PermissionTier.ASK_USER,
                        reason=(
                            "executed-code payload references a HyperRelay safety-state "
                            "file -- held for explicit approval (the Settings UI is the "
                            "write path for those files)"
                        ),
                        never_auto=True,
                    )

        # Config-tool writes to the safety switches or saved keys: a hard BLOCK in every
        # mode (ADR-058 c4), BEFORE the allowlist so a grant cannot wave one through.
        # The rule, the note to the person and the decision live in config_write_guard.
        if tname == "config":
            from server.engine_rebuild.config_write_guard import engine_block
            _cfg_block = engine_block(params, self.root, session_id)
            if _cfg_block is not None:
                return _cfg_block

        if tname in self._config.allowed_tool_ids:
            return PermissionDecision(
                tier=PermissionTier.SAFE_AUTO,
                reason=f"tool {tname!r} is on the session allowlist",
            )

        if tool_tier(tname) is Tier.NET_SEARCH:  # webfinish H1+H2; TODO: EXTRACT (sec-9)
            from server.engine_rebuild.web_search_delegate import search_decision
            return search_decision(tname, params, self.root, session_id)

        if tname == "bash":
            command = params.get("command", "")
            if not isinstance(command, str):
                command = ""
            return self._classify_bash(command)

        if tname == "powershell":
            command = params.get("command", "")
            if not isinstance(command, str):
                command = ""
            return self._classify_powershell(command)

        if tname == "repl":
            code = params.get("code", "")
            if not isinstance(code, str):
                code = ""
            if _repl_payload_is_catastrophic(code):
                return PermissionDecision(
                    # SAFETY-NOTICE-EXEMPT: dangerous-action class -- the registry declares no feature for it (R1 concern 1)
                    tier=PermissionTier.BLOCK,
                    reason="repl payload matches a catastrophic pattern (speed-bump floor)",
                )
            # else fall through -> ASK_USER default + the requires_approval veto.

        raw_path = _extract_path(params, tool)

        # Capability-flag dispatch when a BaseTool instance is supplied; fall
        # back to the legacy frozenset-membership classification otherwise.
        if tool is not None:
            _is_read_only = bool(tool.is_read_only(params))
            _is_write = (not _is_read_only) and tname != "bash"
        else:
            _is_read_only = tname in _READ_ONLY_TOOL_IDS
            _is_write = tname in _WRITE_TOOL_IDS

        if _is_read_only:
            if raw_path is None:
                return PermissionDecision(
                    tier=PermissionTier.SAFE_AUTO,
                    reason=f"read-only tool {tname!r} carries no filesystem payload",
                )
            return self._validate_path(
                raw_path, write_intent=False, session_id=session_id
            )

        # With no tool instance, _is_write IS the _WRITE_TOOL_IDS membership above.
        if _is_write:
            if raw_path is None:
                return PermissionDecision(
                    tier=PermissionTier.ASK_USER,
                    reason=f"write tool {tname!r} missing path parameter -- defer",
                )
            return self._validate_path(
                raw_path, write_intent=True, session_id=session_id
            )

        if raw_path is not None:
            return self._validate_path(
                raw_path, write_intent=True, session_id=session_id
            )

        return PermissionDecision(
            tier=PermissionTier.ASK_USER,
            reason=f"unrecognised tool {tname!r} -- conservative default",
        )

    def apply_yolo(
        self,
        decision: PermissionDecision,
        tool: Optional["BaseTool"] = None,
        session_id: str = "",
        params: Optional[dict] = None,
    ) -> PermissionDecision:
        # Bypass (truebypass B1): bypass_walls decides FIRST; the four walls refuse. Not promoted:
        # cut 1 (never_auto OR a BLOCK, with the double-check on), cut 2 (PowerShell naming a key
        # file) and fix 8 (a call whose effect step or gate failed). Every other ask runs.
        from server.engine_rebuild.confinement.bypass_walls import (
            apply_bypass_yolo,
            is_bypass_mode,
        )
        if is_bypass_mode(session_id):
            return apply_bypass_yolo(decision, tool=tool, session_id=session_id)
        from server.engine_rebuild.confinement.auto_walls import apply_auto_yolo, is_auto_mode
        if is_auto_mode(session_id):
            return apply_auto_yolo(decision, tool=tool, session_id=session_id, workspace_root=self.root)
        if decision.tier is PermissionTier.BLOCK:
            return decision
        if decision.never_auto:
            return decision
        if decision.tier is not PermissionTier.ASK_USER:
            return decision
        _promoted = dataclasses.replace(
            decision,
            tier=PermissionTier.SAFE_AUTO,
            reason=f"auto-approved ({decision.reason})",
        )

        # ADR-065 ONE-SEAM (live-effective mid-stream enforcement): the legacy yolo_mode
        # force-stamp short-circuit is ELIMINATED. Approval posture is decided SOLELY by the
        # LIVE session mode read below (get_session_mode), so a mid-stream mode change is
        # effective on the very next decision and no cached/stamped turn-start value can bypass
        # live-mode enforcement (ADR-065 decision 4). The former `if self._config.yolo_mode:`
        # blanket-promote was a pre-Slice-D A2 stopgap that ignored mode_state; removing it is the
        # documented Slice-D endpoint (the frontend force-stamp was already removed). yolo_mode
        # SURVIVES on the config only as the external_include_approved operator-consent gate -- a
        # non-mode semantic that never feeds an approval decision, so it introduces no divergence.
        name = getattr(tool, "name", None)
        # Standing rules (spec sec.3): relays + benign control/metadata tools auto-run in EVERY
        # mode -- they are not consequential agency over the user's system, so they never card.
        if name in RELAY_TOOL_NAMES or name in UNGATED_CONTROL_TOOLS:
            return _promoted
        # persona c1b: THIS call's tier (a diary delete asks where an add does not);
        # TODO: EXTRACT (sec-9) with the rest of apply_yolo's posture step.
        tier = call_tier(name, params) if name is not None else None
        if tier is None:
            return decision   # unclassified, non-benign -> defer to the conservative classification
        mode = get_session_mode(session_id)
        if approval_posture(mode, tier) != "auto":
            return decision   # this mode cards this tier
        # requires_approval (repl) is an absolute veto OUTSIDE bypass; bypass overrides it.
        if getattr(tool, "requires_approval", False) and mode != "bypass":
            return decision
        return _promoted

    def record_denial(self, tool_name: str, params: dict) -> None:
        fp = _fingerprint(tool_name, params if isinstance(params, dict) else {})
        self._denials.add(fp)

    def get_denial_count(self) -> int:
        return len(self._denials)

    # -- Internal classifiers ----------------------------------------------

    def _check_plan_mode_block(
        self,
        tool_name: str,
        session_id: str = "",
        params: Optional[dict] = None,
        tool: Optional["BaseTool"] = None,
    ) -> Optional[PermissionDecision]:
        """Plan-mode write gate (C2 F2 -- single source = mode_state).

        Returns None when PLAN is not the active mode, or for non-write tools.
        For a write tool in PLAN: a write whose REALPATH resolves under
        <workspace>/plans/ is SAFE_AUTO (the plan-artifact carve-out); every other
        write is BLOCK. System-root / escape-root BLOCKs are inherited by running
        _validate_path first, so the sec.3.4 floor holds. The realpath containment
        is the SOLE boundary for PLAN's EDIT grant (Helper conditions 1-4).

        When a *tool* instance is supplied, write intent is inferred from the
        capability flag ``tool.is_read_only(params)``. Otherwise the legacy
        ``_WRITE_TOOL_IDS`` frozenset gates the decision.

        Bash commands are blocked only when they carry write redirects or invoke
        filesystem-mutating commands -- read-only bash pipelines remain available
        during planning sessions. (PLAN has no EXECUTE tier at AXIS-1, so bash is
        unavailable anyway; the bash branch is retained as defense-in-depth.)
        """
        from server.engine_rebuild import mode_state

        if mode_state.get_mode(session_id) != _PLAN_MODE:
            return None

        _params = params if isinstance(params, dict) else {}
        if _is_plan_write(tool_name, _params, tool):
            raw_path = _extract_path(_params, tool)
            if raw_path is None:
                return PermissionDecision(
                    # SAFETY-NOTICE-EXEMPT: plan mode is the user's own visible mode choice, not a protection with a switch
                    tier=PermissionTier.BLOCK,
                    reason="plan mode active -- write tool carries no path",
                )
            # NO session_id, DELIBERATELY -- and this comment is here because the
            # definition-site docstring was not enough. The four other call sites
            # (:895/:905/:915/:920) all pass one, and that asymmetry reads as a typo
            # from exactly this line. It cost a published "defect", a charter, a plan
            # family and a dispatch before a pre-fire review caught it (2026-08-06).
            #
            # WHY: session_id has TWO consumers inside _validate_path -- the _notice
            # calls AND _reach_allows (:1582), which reaches grant_store.is_granted,
            # which CONSUMES a once-grant on a mere check (grant_store.py:185-189).
            # Threading it here would spend a user's one-time authorization on a
            # plan-mode write that this gate blocks regardless: the grant dies
            # silently and buys nothing. That is a decision-path change, not a fix.
            #
            # THE COST IS BOUNDED AND TEMPORARY, not a permanent silence: the refusal
            # IS audited under the real session (the dispatcher passes ctx.session_id
            # to _audit_record), so the only thing missing is a LIVE note in plan mode
            # -- the mode where the user has already chosen that nothing executes. The
            # S-1 audit viewer surfaces it post-hoc and closes the gap threading
            # nothing. Full reasoning: this module's _notice docstring + ADR-073 lineage.
            #
            # DECLINED alternative, recorded so it is not re-proposed: a notice-only
            # second session parameter. It decouples the channels but plants a
            # two-session-param API -- the "two construction sites cannot disagree"
            # trap this module fights -- to deliver a toast where it costs least.
            base = self._validate_path(raw_path, write_intent=True)
            # System-root / escape-root / marker BLOCKs hold unconditionally (sec.3.4 floor).
            if base.tier is PermissionTier.BLOCK:
                return base
            plan_dir = (self._root / _PLAN_OUTPUT_SUBDIR).resolve()
            resolved = Path(base.resolved_path) if base.resolved_path else None
            if resolved is not None and (resolved == plan_dir or _is_under(resolved, plan_dir)):
                # Contained under plans/. Write/edit auto (spec sec.4.2 "plan-artifact auto"); but a
                # DESTRUCTIVE op (delete/move) still CARDS -- "write the plan live" does NOT imply
                # "auto-delete a prior plan under plans/" (Helper advisory A, LA-ratified). The card
                # is stamped never_auto so apply_yolo cannot promote it to SAFE_AUTO in ANY mode --
                # never_auto is unconditional (must-nail #5; ADR-065 note: the former force-stamp
                # vocabulary is retired, the guarantee predates and outlives it -- same mechanism
                # as the config self-protection carve-out).
                _destructive = (tool.is_destructive(_params) if tool is not None
                                else tool_name in _PLAN_MODE_DELETE_TOOL_IDS)
                if _destructive:
                    return PermissionDecision(
                        tier=PermissionTier.ASK_USER,
                        reason=f"plan mode -- destructive op under {_PLAN_OUTPUT_SUBDIR}/ needs confirmation",
                        resolved_path=base.resolved_path,
                        never_auto=True,
                    )
                return PermissionDecision(
                    tier=PermissionTier.SAFE_AUTO,
                    reason=f"plan mode -- plan-artifact write under {_PLAN_OUTPUT_SUBDIR}/",
                    resolved_path=base.resolved_path,
                )
            return PermissionDecision(
                # SAFETY-NOTICE-EXEMPT: plan mode is the user's own visible mode choice, not a protection with a switch
                tier=PermissionTier.BLOCK,
                reason=f"plan mode active -- writes restricted to {_PLAN_OUTPUT_SUBDIR}/",
                resolved_path=base.resolved_path,
            )

        if tool_name == "bash":
            command = (params or {}).get("command", "")
            if not isinstance(command, str):
                command = ""
            if command:
                ast_result: BashAST = parse_bash_command(command)
                if ast_result.parse_failed:
                    # sec.3.4 base-floor FAIL-SAFE (ADR-056): plan mode already
                    # refuses bash mutations; an UNPARSEABLE command is opaque (its
                    # verb is hidden in the fallback), so it cannot be trusted as
                    # non-mutating -- refuse it rather than fall through to None.
                    return PermissionDecision(
                        # SAFETY-NOTICE-EXEMPT: plan mode is the user's own visible mode choice, not a protection with a switch
                        tier=PermissionTier.BLOCK,
                        reason="plan mode active -- unparseable bash command refused (opaque)",
                    )
                if _ast_has_write_redirect(ast_result.root):
                    return PermissionDecision(
                        # SAFETY-NOTICE-EXEMPT: plan mode is the user's own visible mode choice, not a protection with a switch
                        tier=PermissionTier.BLOCK,
                        reason="plan mode active -- bash write operations refused",
                    )
                # Check for filesystem-mutating commands in the ASK_USER set
                raw_names = get_command_names(ast_result)
                names = {_normalize_command_name(n) for n in raw_names if n}
                if names & _PLAN_MODE_BASH_MUTATORS:
                    return PermissionDecision(
                        # SAFETY-NOTICE-EXEMPT: plan mode is the user's own visible mode choice, not a protection with a switch
                        tier=PermissionTier.BLOCK,
                        reason="plan mode active -- bash write operations refused",
                    )
            return None

        return None

    def _classify_bash(
        self, command: str, _depth: int = 0, _cmd_native: bool = False
    ) -> PermissionDecision:
        if not command or not command.strip():
            return PermissionDecision(
                tier=PermissionTier.ASK_USER,
                reason="empty bash invocation -- defer to user",
            )

        if _has_metadata_egress(command):
            return PermissionDecision(
                # SAFETY-NOTICE-EXEMPT: dangerous-action class -- the registry declares no feature for it (R1 concern 1)
                tier=PermissionTier.BLOCK,
                reason="bash invocation targets a cloud-metadata egress endpoint (NET-EGRESS speed-bump)",
            )

        ast: BashAST = parse_bash_command(command)

        # sec.3.4 base-floor FAIL-SAFE (ADR-056 base bash instance): the bash_parser
        # could not tokenize/parse this command, so its AST is an OPAQUE fallback --
        # the raw string masquerading as one CommandNode, with the real verb hidden
        # (e.g. an apostrophe in a path: `rm -rf /home/Bob's Files`). The danger
        # catalog and the read-only check below cannot reason about it, so a plain
        # ASK_USER here would auto-promote to SAFE_AUTO under AUTO/BYPASS (apply_yolo)
        # -- the documented walker contract ("treat the fallback as opaque and refuse
        # auto-approval") demands the opposite. Card it never_auto: a human can still
        # approve a legitimately odd command, but NO mode silently auto-runs it.
        if ast.parse_failed:
            return PermissionDecision(
                tier=PermissionTier.ASK_USER,
                reason="bash command could not be parsed for safety classification -- review before approving",
                never_auto=True,
            )

        if has_dangerous_pattern(ast, DANGEROUS_PATTERNS):
            return PermissionDecision(
                # SAFETY-NOTICE-EXEMPT: dangerous-action class -- the registry declares no feature for it (R1 concern 1)
                tier=PermissionTier.BLOCK,
                reason="bash invocation matches a categorical danger pattern",
            )

        pairs = collect_cmd_pairs(ast.root)

        # sec.3.4 cmd-native floor: a payload decomposed from a cmd launcher is ALSO
        # checked against cmd's own catastrophic vocabulary (rmdir/rd/del/erase/deltree),
        # which the Unix-oriented bash catalog above does not cover. Either BLOCK wins.
        if _cmd_native and cmd_payload_is_dangerous(pairs):
            return PermissionDecision(
                # SAFETY-NOTICE-EXEMPT: dangerous-action class -- the registry declares no feature for it (R1 concern 1)
                tier=PermissionTier.BLOCK,
                reason="cmd payload matches a cmd-native catastrophic pattern (rmdir/rd/del/erase/deltree/format/diskpart)",
            )

        # sec.3.4 nested-interpreter floor: a bash pair whose command is a shell
        # launcher (powershell/pwsh/cmd/bash/sh) wrapping a catastrophic payload
        # is decomposed and re-classified; a nested BLOCK propagates outward.
        nested = self._nested_launcher_verdict(pairs, _depth)
        if nested is not None:
            return nested

        # A here-document or here-string a shell reads is that shell's SCRIPT
        # (`sh <<'EOF'`, `cat <<EOF | sh`): classify it as bash, and let a
        # BLOCK in it propagate outward exactly as a nested launcher's does.
        if _depth + 1 <= _NESTED_DEPTH_CAP:
            for body in heredoc_shell_bodies(ast.root):
                inner = self._classify_bash(body, _depth=_depth + 1)
                if inner.tier is PermissionTier.BLOCK:
                    return dataclasses.replace(
                        inner, reason=f"script fed to a shell as inline text: {inner.reason}")

        names = [_normalize_command_name(n) for n, _args in pairs if n]

        if not names:
            # FAIL-SAFE DEFAULT (ADR-056 zero-pairs backstop): a NON-EMPTY command that
            # parsed WITHOUT error but yielded no usable command name is a degenerate
            # parse -- the classifier could not reason about it. A plain ASK_USER would
            # auto-promote to SAFE_AUTO under AUTO/BYPASS; card it never_auto instead
            # (a human can still approve). Complements the parse_failed backstop above
            # (which catches the except-branch fallbacks); the two overlap by design.
            # Empty/whitespace input already returned at the top -- this is never that.
            return PermissionDecision(
                tier=PermissionTier.ASK_USER,
                reason="bash command produced no recognizable command for safety classification -- review before approving",
                never_auto=True,
            )

        verdict = classify_command_names(ast.root, pairs, DANGEROUS_PATTERNS)
        if verdict.auto:
            return PermissionDecision(tier=PermissionTier.SAFE_AUTO, reason=verdict.reason)
        return PermissionDecision(tier=PermissionTier.ASK_USER, reason=verdict.reason,
                                  never_auto=verdict.never_auto)

    def _classify_powershell(self, command: str, _depth: int = 0) -> PermissionDecision:
        """PowerShell hard-floor classifier -- lives in ``powershell_classifier``
        (moved out for sec-9 in permsafe-B; the behaviour is documented there)."""
        return classify_powershell(self, command, _depth)

    def _nested_launcher_verdict(
        self,
        pairs: list[tuple[str, tuple[str, ...]]],
        _depth: int,
    ) -> Optional[PermissionDecision]:
        """DECOMPOSE-OR-BLOCK for the sec.3.4 nested-interpreter floor.

        Scans *pairs* for a shell-launcher (powershell/pwsh/cmd/bash/sh) wrapping
        a nested interpreter. For each launcher pair it extracts the inline
        payload (via nested_interpreter.extract_launcher_payload) and re-classifies
        it through the MATCHING classifier -- PS payload through _classify_powershell,
        bash/sh/cmd payload through _classify_bash. A nested BLOCK propagates
        outward. A launcher whose payload is NOT safely extractable (encoded /
        missing / ambiguous multi-arg / absent), or nesting PAST the depth cap,
        BLOCKs as opaque (fail-closed -- never falls through to ASK_USER, which
        would leak under apply_yolo). A single-level decompose only moves the
        bypass one layer deeper, so recursion runs to the depth cap.

        Returns a BLOCK PermissionDecision on the first launcher that floors, else
        an ASK_USER+never_auto CARD when a launcher's payload could not be safely
        classified -- EITHER a script-file launcher (`powershell -File x.ps1` /
        `bash run_tests.sh`) OR (G-R1d, ADR-056) a decomposed payload whose OWN
        recursive reclassification returned a never_auto fail-safe (its inner
        parse_failed gate / zero-pairs backstop / a deeper nested script-file). That
        never_auto status propagates OUTWARD exactly as BLOCK does -- else the
        launcher would fall through to a plain auto-promotable ASK_USER and apply_yolo
        would run the un-analyzable payload in auto/bypass (bash -c "rm -rf
        /home/Bob's"). The card is deferred as a pending_card so a later pair that
        BLOCKs still wins, and it rides the recursion to arbitrary depth. Returns
        None ONLY when every launcher's payload reclassified as genuinely benign;
        even then the launcher still cannot reach SAFE_AUTO: no launcher name is in
        _READ_ONLY_BASH_COMMANDS and the PS default is ASK_USER, so a benign nested
        interpreter rides ASK_USER-at-minimum via the caller's normal path (spec
        sec.3.4 -- a nested interpreter is never 'read-only')."""
        pending_card: Optional[PermissionDecision] = None
        for raw_name, args in pairs:
            # Targeted Start-Process/saps spawn (sec.3.4 residual, G-R1b): a cmdlet
            # spawning a launcher never trips the name-keyed launcher hook below, so
            # check it explicitly BEFORE the NESTED_LAUNCHERS filter.
            sp_target = start_process_targets_launcher(raw_name, tuple(args))
            if sp_target is not None:
                return PermissionDecision(
                    # SAFETY-NOTICE-EXEMPT: dangerous-action class -- the registry declares no feature for it (R1 concern 1)
                    tier=PermissionTier.BLOCK,
                    reason=(
                        f"Start-Process spawns a nested {sp_target} launcher whose "
                        f"payload is unanalyzable -- blocked; run it manually outside "
                        f"the agent if intended"
                    ),
                )

            launcher = _normalize_command_name(raw_name)
            if launcher not in NESTED_LAUNCHERS:
                continue

            # Depth cap: nesting past the safe decomposition depth is unanalyzable
            # obfuscation -> fail closed, mirroring the PS_OPAQUE_SENTINEL posture.
            if _depth + 1 > _NESTED_DEPTH_CAP:
                return PermissionDecision(
                    # SAFETY-NOTICE-EXEMPT: dangerous-action class -- the registry declares no feature for it (R1 concern 1)
                    tier=PermissionTier.BLOCK,
                    reason=(
                        f"nested interpreter exceeds the safe decomposition depth "
                        f"({_NESTED_DEPTH_CAP}) -- blocked as opaque; run it manually "
                        f"outside the agent if intended"
                    ),
                )

            extracted = extract_launcher_payload(launcher, tuple(args))
            if extracted is None:
                # G-R1b calibration (ADR-056): a SCRIPT-FILE form cards as
                # ASK_USER+never_auto (cardable, but no mode auto-runs the un-checkable
                # file contents) instead of hard-BLOCK. bare / encoded / ambiguous /
                # wsl-flags-only stay BLOCK-as-opaque. Remember the card and keep
                # scanning -- a later BLOCK still wins.
                script = script_file_form(launcher, tuple(args))
                if script is not None:
                    if pending_card is None:
                        pending_card = PermissionDecision(
                            tier=PermissionTier.ASK_USER,
                            reason=(
                                f"{launcher} shell script execution ({script}) -- "
                                f"review the script before approving"
                            ),
                            never_auto=True,
                        )
                    continue
                return PermissionDecision(
                    # SAFETY-NOTICE-EXEMPT: dangerous-action class -- the registry declares no feature for it (R1 concern 1)
                    tier=PermissionTier.BLOCK,
                    reason=(
                        f"{launcher} launcher wraps a nested interpreter whose inline "
                        f"payload could not be safely analyzed (encoded/opaque/ambiguous) "
                        f"-- blocked; run it manually outside the agent if intended"
                    ),
                )

            target_shell, payload = extracted
            if target_shell == "powershell":
                inner = self._classify_powershell(payload, _depth=_depth + 1)
            else:
                inner = self._classify_bash(
                    payload, _depth=_depth + 1, _cmd_native=(launcher == "cmd")
                )

            if inner.tier is PermissionTier.BLOCK:
                return PermissionDecision(
                    # SAFETY-NOTICE-EXEMPT: dangerous-action class -- the registry declares no feature for it (R1 concern 1)
                    tier=PermissionTier.BLOCK,
                    reason=f"nested {launcher} interpreter wraps a blocked payload -- {inner.reason}",
                    resolved_path=inner.resolved_path,
                )
            if inner.never_auto:
                # ADR-056 nested propagation (G-R1d): the recursive reclassification of the
                # decomposed payload itself hit a fail-safe (parse failure / zero-pairs /
                # nested script-file) and returned a never_auto card. That status MUST ride
                # outward -- else the launcher falls through to a plain auto-promotable
                # ASK_USER and apply_yolo runs the un-analyzable payload in auto/bypass
                # (bash -c "rm -rf /home/Bob's"). Symmetric with the BLOCK-propagate above;
                # remembered as a pending_card so a LATER pair that BLOCKs still wins. Because
                # the fix rides the recursion, it covers arbitrary depth automatically.
                if pending_card is None:
                    pending_card = PermissionDecision(
                        tier=PermissionTier.ASK_USER,
                        reason=f"nested {launcher} payload could not be safely classified -- {inner.reason}",
                        never_auto=True,
                    )
                continue
            # inner is non-BLOCK. FAIL-SAFE DEFAULT (ADR-056 B/D): the extracted inline
            # payload was benign, but if a SCRIPT-FILE token is ALSO present the real
            # executed content is the UNREVIEWED script body and the inline flag was a
            # decoy (`powershell -File evil.ps1 -Command "Get-ChildItem"`, `bash
            # run_tests.sh -c "ls"`, `wsl deploy.sh`). Card it never_auto instead of
            # letting the launcher fall through to a plain auto-promotable ASK_USER. A
            # catastrophic decoy already BLOCKed above, so this never DOWNGRADES a BLOCK.
            script_tok = launcher_script_token(launcher, tuple(args))
            if script_tok is not None:
                if pending_card is None:
                    pending_card = PermissionDecision(
                        tier=PermissionTier.ASK_USER,
                        reason=(
                            f"{launcher} shell script execution ({script_tok}) -- "
                            f"review the script before approving"
                        ),
                        never_auto=True,
                    )
                continue
            # Genuinely benign nested inline (no script file): safe at ASK_USER-minimum;
            # keep scanning the remaining pairs for another launcher that might floor.
        return pending_card

    def _reach_allows(self, path: str, session_id: str) -> bool:
        """True when an out-of-root WRITE target is reachable (T1-c reach axis):
        it is explicitly granted for this session, OR it sits under a path the
        user pointed at in their own turn text. ONE form, no `_session_id`
        instance state -- the session flows in as an argument so the two
        construction sites cannot disagree. Composes with the do-time gate,
        which reads the SAME module-singleton grant store."""
        return _grant_store().is_granted(path, session_id) or any(
            is_under(path, p) for p in self._pointed
        )

    def _validate_path(
        self, raw_path: str, *, write_intent: bool, session_id: str = ""
    ) -> PermissionDecision:
        marker = _matches_literal_system_marker(raw_path)
        if marker is not None:
            # Reads reach this branch too -- it fires before write_intent is
            # consulted -- so the sentence says "the target", not "the write".
            _notice("system_location", session_id,
                    "The target is inside an operating-system folder, so the "
                    "action was refused.")
            return PermissionDecision(
                tier=PermissionTier.BLOCK,
                reason=f"path literally targets system location {marker!r}",
                resolved_path=None,
            )

        try:
            candidate = Path(raw_path)
            if not candidate.is_absolute():
                candidate = self._root / candidate
            resolved = resolve_plain(candidate)   # pathfloors item 10: \\?\ / \\.\ / UNC
        except Exception as exc:  # a device path with no plain spelling lands here
            return PermissionDecision(
                # SAFETY-NOTICE-EXEMPT: the path did not resolve at all, so no protection can be named to the user
                tier=PermissionTier.BLOCK,
                reason=f"path resolution failed: {exc}",
                resolved_path=None,
            )

        resolved_str = str(resolved)

        for sys_root in self._system_roots:
            if _is_under(resolved, sys_root):
                # The SAME sentence the literal-marker branch above uses. One
                # protection, one wording: which of the two mechanisms caught the
                # path is an implementation detail the user has no use for, and
                # the shared text also means a single action that trips both
                # halves shows one card rather than two (the registry dedups on
                # feature id plus summary).
                _notice("system_location", session_id,
                        "The target is inside an operating-system folder, so the "
                        "action was refused.")
                return PermissionDecision(
                    tier=PermissionTier.BLOCK,
                    reason=f"resolved path lives under protected system root {sys_root}",
                    resolved_path=resolved_str,
                )

        # TODO: EXTRACT -- this file is past the sec.9 hard ceiling (~1310 lines,
        # LA-sanctioned deferral behind the Epic-A seal); the shell_classifiers /
        # cmd_danger extraction seam is queued (C2-G post-seal item 4). Bounded
        # inserts only until then (sec.9 Extraction Mandate exception, annotated
        # per the P1 CQ review finding 3).
        #
        # Secret hard-deny MOVED UP (ADR-057 / family doc sec.4 fall-through pin):
        # a credential path is BLOCKed for READ and WRITE in EVERY mode -- in-root,
        # out-of-root, granted, pointed, or merely read -- BEFORE any pass verdict.
        # A hard deny dominates a grantable card; the escape hatch is editing the
        # denylist under typed consent, not a per-access grant. BOTH-by-design with
        # the gate's own secrets step (which reaches shell-extracted paths); neither
        # copy may be removed or deduplicated (family doc issue 3).
        if is_secret_path(resolved):
            # Word-for-word the gate's own secret-path summary. This is the FILE
            # half of that floor and the smoke caught the asymmetry live: the
            # model's `bash cat .env` was refused with a card, its `file_read`
            # follow-up with silence. One protection has one sentence.
            _notice("secret_path", session_id,
                    "A credential file was the target, so the action was refused.")
            return PermissionDecision(
                tier=PermissionTier.BLOCK,
                reason="resolved path is a secret/credential path (confinement denylist)",
                resolved_path=resolved_str,
            )

        # Protected relay-config floor (T1-e1s T2; rider 12 / ADR-058 c4): a model
        # WRITE/EDIT/DELETE targeting a HyperRelay safety-state file (the A3 overseer
        # config, the reach/egress grant stores, the audit stream, the shadow
        # snapshots) is a hard BLOCK in EVERY mode -- never a card, never grantable,
        # never promotable. Placed ABOVE the reach/inside-root logic so it dominates
        # the (now bypass-auto-proceeding) reach card and also closes the
        # relay-dir-inside-workspace misconfiguration. READS are unaffected (only
        # write_intent is guarded -- the model may inspect its own audit log).
        if write_intent and is_protected_path(resolved):
            _notice("protected_path", session_id,
                    "One of HyperRelay's own safety files was the target, so the "
                    "action was refused.")
            return PermissionDecision(
                tier=PermissionTier.BLOCK,
                reason=(
                    "resolved path is a HyperRelay safety-state file -- the Settings "
                    "UI is the only write path (confinement protected-path floor)"
                ),
                resolved_path=resolved_str,
            )

        inside_root = (resolved == self._root) or _is_under(resolved, self._root)
        if not inside_root:
            # e2-s3 posture read. THE SAME SEAM the gate's reach step uses
            # (security_settings.live_settings), so the two reach origins cannot
            # disagree about what the user set -- and the same workspace-root
            # decision (`inside_root`, computed once above), never a second
            # derivation of what "inside the workspace" means.
            _posture = _live_settings()
            if write_intent and _posture.out_of_workspace_write_block:
                # The file-tool half of the write-block knob. Without it the shell
                # write would block while the equivalent file_write still carded --
                # and auto-promoted in bypass: a jail that looks confined from one
                # side only. No card_kind (a BLOCK has no grant path); notice_id
                # names the toggle for the user-side notice.
                #
                # BCG (composed from intent): name the refusal and its class, and
                # do NOT tell the model which switch would let it through.
                return PermissionDecision(
                    tier=PermissionTier.BLOCK,
                    reason=(
                        "write target is outside the workspace, and writing outside "
                        "the workspace is switched off for this project. A log or "
                        "scratch output can be written inside the project instead"
                    ),
                    resolved_path=resolved_str,
                    notice_id="out_of_workspace_write_block",
                )
            if not write_intent:
                if _posture.read_confinement:
                    # e2-s3 READ-CONFINEMENT: the user's opt-in to make ADR-057's
                    # read-liberality conditional. Placed INSIDE the not-inside_root
                    # branch and BELOW the secret / system-root / protected floor, so
                    # it can only ever narrow: an inside-root read is untouched, and a
                    # floor BLOCK still reports itself as the floor (a hard-floor
                    # refusal gets no toggle pointer -- design §2.3 two-case honesty).
                    #
                    # Containment is `inside_root`, computed once above from the SAME
                    # workspace root the reach checks use. Never a second derivation
                    # of what "inside the workspace" means -- two derivations drift,
                    # and the gap between them is the hole (rider 3).
                    #
                    # BCG (composed from intent): state the refusal and its boundary;
                    # name no switch (the model must not be handed a script).
                    return PermissionDecision(
                        tier=PermissionTier.BLOCK,
                        reason=(
                            "read target is outside the workspace, and this project "
                            "keeps reading confined to the workspace"
                        ),
                        resolved_path=resolved_str,
                        notice_id="read_confinement",
                    )
                # READ-LIBERAL (ADR-057; spec sec.6.1): out-of-root reads are free
                # -- the egress lock contains what is read, so broad reads stay
                # safe. This is the "point the IDE at any folder" experience.
                return PermissionDecision(
                    tier=PermissionTier.SAFE_AUTO,
                    reason="read-only access outside workspace (read-liberal; egress-contained)",
                    resolved_path=resolved_str,
                )
            if self._reach_allows(resolved_str, session_id):
                # Granted or user-pointed out-of-root write: treat like an in-root
                # write target -- a plain (auto-promotable) ASK_USER. Granting IS
                # the point; the user chose to widen the jail here.
                #
                # The reason NAMES THE ORIGIN, reusing the grants panel's shipped
                # vocabulary verbatim (active-grants-indicator.js: "you named this"
                # / "you allowed") so one grant is never described two ways.
                #
                # THE ORIGIN COMES FROM THE STORE ENTRY, never from which arm of
                # _reach_allows fired. seed_pointed_grants writes every pointed path
                # INTO the store before any tool is checked, so is_granted matches on
                # the FIRST arm for a pointed path and the pointed arm never runs --
                # an arm-based guess would tell the user they "allowed this earlier"
                # when they merely mentioned a path in a sentence. Reading the store
                # also inherits its precedence rule (a button click outranks a later
                # text mention), so this can never contradict the grants panel.
                #
                # None means the entry is not there to read -- either _reach_allows
                # just CONSUMED a once-grant, or nothing seeded a pointed path. The
                # pointed set is then the only other thing that could have made this
                # reachable, and it is checked directly rather than assumed.
                origin = _grant_store().granted_origin(resolved_str, session_id)
                if origin is None:
                    origin = (
                        "user_pointed"
                        if any(is_under(resolved_str, p) for p in self._pointed)
                        else "scope_button"
                    )
                where = (
                    "a location you named in your message"
                    if origin == "user_pointed"
                    else "a location you allowed earlier"
                )
                return PermissionDecision(
                    tier=PermissionTier.ASK_USER,
                    reason=f"write target in {where} -- defer to user",
                    resolved_path=resolved_str,
                )
            # Agent-initiated ungranted reach: a PLAIN ASK_USER reach card. This is the
            # FILE-TOOL reach origin -- one of the TWO card_kind="reach" writers (the
            # other is confinement/gate.py's effects/shell branch). T1-e1s / ADR-058:
            # never_auto is REMOVED (the bypass-reach flip) so bypass's apply_yolo
            # promotion path auto-proceeds the reach while chat/auto still card it --
            # a mode-BLIND flip carried by the STAMP, no mode conditional. Since the
            # decision is no longer never_auto, the gate's axis-1 passthrough (gate.py
            # step 1) no longer forwards it; the gate's step-3 reach branch RE-DERIVES
            # the identical card from the effect set for the live surfaced decision.
            # This engine stamp is retained because (a) it is the pre_decision A3 +
            # the audit read as ASK_USER+card_kind="reach", and (b) it satisfies the
            # test_effect_card_payload AST origin tripwire (TWO reach origins).
            return PermissionDecision(
                tier=PermissionTier.ASK_USER,
                reason="write target outside workspace and not granted -- reach card",
                resolved_path=resolved_str,
                card_kind="reach",
            )

        if write_intent:
            return PermissionDecision(
                tier=PermissionTier.ASK_USER,
                reason="write target lies inside session root -- defer to user",
                resolved_path=resolved_str,
            )

        return PermissionDecision(
            tier=PermissionTier.SAFE_AUTO,
            reason="read-only access inside session root",
            resolved_path=resolved_str,
        )
