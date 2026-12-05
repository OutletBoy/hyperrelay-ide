"""A0a -- shared danger engine. The bash-regression block pins behavior
across the has_dangerous_pattern extraction (behavior-preserving refactor)."""
from server.engine_rebuild.bash_parser import parse_bash_command, has_dangerous_pattern
from server.engine_rebuild.permission_engine import DANGEROUS_PATTERNS


def _bash_blocks(cmd: str) -> bool:
    return has_dangerous_pattern(parse_bash_command(cmd), DANGEROUS_PATTERNS)


def test_bash_regression_catastrophic_still_blocks():
    # Representative catastrophic forms that MUST stay BLOCKed post-refactor.
    for cmd in (
        "rm -rf /",
        "rm -r -f /tmp/x",
        "echo \"$(rm -rf /)\"",          # embedded subshell
        "dd if=/dev/zero of=/dev/sda",
        "mkfs.ext4 /dev/sdb",
        "sudo rm -rf /",
        "{rm,-rf,/}",                    # brace-expansion form
    ):
        assert _bash_blocks(cmd), f"regression: {cmd!r} no longer blocks"


def test_bash_regression_benign_still_passes():
    for cmd in ("ls -la", "cat file.txt", "grep -r foo .", "git status"):
        assert not _bash_blocks(cmd), f"regression: {cmd!r} wrongly blocks"


from server.engine_rebuild.shell_danger import (
    DangerousPattern, matches_danger, bash_flag_matcher, ps_flag_matcher,
)


def test_engine_bash_match_via_flag_matcher():
    pats = [DangerousPattern(commands=("rm",), flags=("-r", "-f"), description="x")]
    # pairs are shell-NEUTRAL: list[(cmd_name, args_tuple)] of plain strings.
    assert matches_danger([("rm", ("-rf",))], pats, bash_flag_matcher) is True   # bundle
    assert matches_danger([("rm", ("file",))], pats, bash_flag_matcher) is False


def test_engine_PS_SEAM_sketch():
    # CAVEAT 2(c): prove the interface generalizes to PS named-params with a
    # PAPER pair (A0b will produce these from real PS text). Remove-Item is
    # catastrophic; -Recurse abbreviates to -rec / -r; case-insensitive.
    pats = [DangerousPattern(
        commands=("Remove-Item",), flags=("-Recurse",),
        description="recursive delete", case_sensitive=False,
    )]
    assert matches_danger([("Remove-Item", ("-Recurse", "-Force"))], pats, ps_flag_matcher) is True
    assert matches_danger([("remove-item", ("-rec",))], pats, ps_flag_matcher) is True   # abbrev + case
    assert matches_danger([("Remove-Item", ("-r",))], pats, ps_flag_matcher) is True     # 1-char abbrev
    assert matches_danger([("Get-Item", ("-Recurse",))], pats, ps_flag_matcher) is False # wrong cmdlet
